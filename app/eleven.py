"""Acesso à ElevenLabs: conta, vozes, tokens temporários e fala em tempo real.

O SDK oficial cobre tudo menos a fala em tempo real: o cliente assíncrono não
oferece `convert_realtime`, então `Fala` usa o WebSocket documentado em
https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-stream-input
"""
import base64
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import httpx
from elevenlabs import AsyncElevenLabs, VoiceSettings
from elevenlabs.core import ApiError
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

registro = logging.getLogger("assistente.eleven")

MODELOS_FALA = {
    "eleven_flash_v2_5": "Rápida",
    "eleven_multilingual_v2": "Mais expressiva",
}
MODELO_ESCUTA = "scribe_v3_live"
TAXA_FALA = 24_000
BYTES_POR_MS = TAXA_FALA * 2 / 1000
FRASE_TESTE = "Olá! É assim que eu vou soar nas nossas conversas. Gostou desta voz?"

MENSAGENS = {
    "nao_configurado": "A ElevenLabs ainda não está conectada. Cadastre a API Key em Configurações de Voz.",
    "chave_invalida": "A ElevenLabs recusou a API Key. Confira se ela foi copiada inteira e se ainda está ativa.",
    "sem_permissao": "A API Key é válida, mas não tem uma permissão necessária.",
    "sem_creditos": "Os créditos da conta ElevenLabs acabaram ou o plano não inclui este recurso.",
    "muitas_requisicoes": "A ElevenLabs está recebendo pedidos demais desta conta. Tente de novo em alguns segundos.",
    "voz_inexistente": "A voz escolhida não está mais disponível na conta. Selecione outra.",
    "sem_conexao": "Não consegui falar com a ElevenLabs. Verifique a internet e tente de novo.",
    "indisponivel": "A ElevenLabs está com problemas no momento. Tente de novo em instantes.",
    "recusado": "A ElevenLabs recusou o pedido.",
}


class ErroVoz(Exception):
    def __init__(self, codigo: str, detalhe: str = ""):
        self.codigo = codigo
        self.mensagem = MENSAGENS[codigo] + (f" ({detalhe})" if detalhe else "")
        super().__init__(self.mensagem)


def classificar(status: int | None, motivo: str, mensagem: str = "") -> ErroVoz:
    """Traduz os erros da API. `motivo` é detail.status/code ou o campo `error` do WebSocket."""
    motivo = (motivo or "").lower()
    if "missing_permission" in motivo:
        return ErroVoz("sem_permissao", mensagem)
    if "invalid_api_key" in motivo or "auth" in motivo:
        return ErroVoz("chave_invalida")
    if "quota" in motivo or "payment" in motivo or "credits" in motivo or status == 402:
        return ErroVoz("sem_creditos")
    if "voice" in motivo and ("not_found" in motivo or "not_exist" in motivo):
        return ErroVoz("voz_inexistente")
    if status == 429 or "rate_limit" in motivo or "concurrent" in motivo or "busy" in motivo:
        return ErroVoz("muitas_requisicoes")
    if status == 401:
        return ErroVoz("chave_invalida")
    if status == 403:
        return ErroVoz("sem_permissao", mensagem)
    if status and status >= 500:
        return ErroVoz("indisponivel")
    return ErroVoz("recusado", mensagem or motivo)


def _traduzir(erro: Exception) -> ErroVoz:
    if isinstance(erro, ApiError):
        corpo = erro.body if isinstance(erro.body, dict) else {}
        detalhe = corpo.get("detail")
        if not isinstance(detalhe, dict):
            detalhe = {}
        motivo = " ".join(str(detalhe.get(c) or "") for c in ("status", "code"))
        registro.warning("ElevenLabs respondeu %s (%s) request_id=%s",
                         erro.status_code, motivo, detalhe.get("request_id"))
        return classificar(erro.status_code, motivo, str(detalhe.get("message") or ""))
    registro.warning("Falha de rede com a ElevenLabs: %s", type(erro).__name__)
    return ErroVoz("sem_conexao")


@dataclass(frozen=True)
class AjusteVoz:
    voice_id: str
    modelo: str = "eleven_flash_v2_5"
    velocidade: float = 1.0
    estabilidade: float = 0.5
    estilo: float = 0.0

    @classmethod
    def das_preferencias(cls, p: dict) -> "AjusteVoz":
        return cls(p["voice_id"], p["modelo"], p["velocidade"], p["estabilidade"], p["estilo"])

    def configuracao(self) -> dict:
        return {"stability": self.estabilidade, "similarity_boost": 0.75,
                "style": self.estilo, "speed": self.velocidade}

    def idioma(self) -> dict:
        # A documentação informa que o multilingual_v2 não aceita language_code.
        return {} if self.modelo == "eleven_multilingual_v2" else {"language_code": "pt"}


class Eleven:
    def __init__(self, chave: str, url: str, url_ws: str):
        self._chave = chave
        self._url_ws = url_ws
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8), follow_redirects=True)
        self._sdk = AsyncElevenLabs(api_key=chave, base_url=url, httpx_client=self._http)

    async def fechar(self) -> None:
        await self._http.aclose()

    async def _chamar(self, corrotina):
        try:
            return await corrotina
        except (ApiError, httpx.HTTPError) as erro:
            raise _traduzir(erro) from None

    async def conta(self) -> dict:
        """Confere a chave com uma chamada real. Levanta ErroVoz se algo essencial falhar."""
        await self._chamar(self._sdk.voices.search(page_size=1, include_total_count=False))
        try:
            plano = await self._chamar(self._sdk.user.subscription.get())
        except ErroVoz as erro:
            if erro.codigo != "sem_permissao":
                raise
            return {}  # chave restrita sem "User: read": funciona, só não mostra o plano
        return {"plano": plano.tier, "creditos_usados": plano.character_count,
                "creditos_limite": plano.character_limit}

    @staticmethod
    def _resumir(voz) -> dict:
        rotulos = voz.labels or {}
        categoria = getattr(voz.category, "value", voz.category)
        dona = bool(getattr(voz, "is_owner", False))
        idiomas = {str(i.language) for i in (voz.verified_languages or [])}
        if rotulos.get("language"):
            idiomas.add(rotulos["language"])
        return {
            "voice_id": voz.voice_id,
            "nome": voz.name or voz.voice_id,
            "descricao": voz.description or "",
            "rotulos": [v for k, v in rotulos.items() if k in ("accent", "gender", "age", "descriptive") and v],
            "portugues": any(i.lower().startswith("pt") for i in idiomas),
            "categoria": categoria,
            "clonada": categoria == "cloned" or (categoria == "professional" and dona),
        }

    async def vozes(self, busca: str | None = None) -> list[dict]:
        achadas, pagina = [], None
        for _ in range(10):  # até mil vozes
            r = await self._chamar(self._sdk.voices.search(
                page_size=100, next_page_token=pagina, search=busca or None, include_total_count=False))
            achadas += [self._resumir(v) for v in r.voices]
            pagina = r.next_page_token
            if not r.has_more or not pagina:
                break
        unicas = {v["voice_id"]: v for v in achadas}
        return sorted(unicas.values(), key=lambda v: (not v["portugues"], v["nome"].lower()))

    async def voz(self, voice_id: str) -> dict:
        r = await self._chamar(self._sdk.voices.search(voice_ids=[voice_id], include_total_count=False))
        for v in r.voices:
            if v.voice_id == voice_id:
                return self._resumir(v)
        raise ErroVoz("voz_inexistente")

    async def token_escuta(self, segundos: int) -> str:
        """Token de uso único: é a única credencial que chega ao navegador."""
        r = await self._chamar(self._sdk.tokens.single_use.create(
            "realtime_scribe", max_session_duration_seconds=segundos))
        return r.token

    def url_escuta(self, token: str) -> str:
        return f"{self._url_ws}/v1/speech-to-text/realtime?" + urlencode({
            "model_id": MODELO_ESCUTA, "token": token, "audio_format": "pcm_16000",
            "language_code": "pt", "commit_strategy": "turn_prediction",
            "vad_silence_threshold_secs": "1.2"})

    async def amostra(self, ajuste: AjusteVoz) -> bytes:
        pedacos = []
        try:
            async for pedaco in self._sdk.text_to_speech.stream(
                    ajuste.voice_id, text=FRASE_TESTE, model_id=ajuste.modelo,
                    output_format="mp3_44100_128", voice_settings=VoiceSettings(**ajuste.configuracao()),
                    **ajuste.idioma()):
                pedacos.append(pedaco)
        except (ApiError, httpx.HTTPError) as erro:
            raise _traduzir(erro) from None
        return b"".join(pedacos)

    async def abrir_fala(self, ajuste: AjusteVoz) -> "Fala":
        consulta = urlencode({"model_id": ajuste.modelo, "output_format": f"pcm_{TAXA_FALA}",
                              "auto_mode": "true", "inactivity_timeout": 60, **ajuste.idioma()})
        url = f"{self._url_ws}/v1/text-to-speech/{quote(ajuste.voice_id, safe='')}/stream-input?{consulta}"
        try:
            ws = await connect(url, additional_headers={"xi-api-key": self._chave},
                               open_timeout=10, close_timeout=1, max_size=None)
        except InvalidStatus as erro:
            raise classificar(erro.response.status_code, "") from None
        except (OSError, TimeoutError, WebSocketException) as erro:
            raise _traduzir(erro) from None
        fala = Fala(ws)
        await fala.iniciar(ajuste)
        return fala


class Fala:
    """Uma resposta falada. Guarda o alinhamento para saber o que já foi ouvido."""

    def __init__(self, ws):
        self._ws = ws
        self._ms = 0.0
        self._alinhamento: list[tuple[float, str]] = []

    async def iniciar(self, ajuste: AjusteVoz) -> None:
        await self._mandar(" ", voice_settings=ajuste.configuracao())

    async def enviar(self, frase: str) -> None:
        await self._mandar(frase.strip() + " ")

    async def terminar(self) -> None:
        await self._mandar("")

    async def _mandar(self, texto: str, **extra) -> None:
        try:
            await self._ws.send(json.dumps({"text": texto, **extra}))
        except ConnectionClosed:
            pass  # o motivo real chega por audios()

    async def audios(self) -> AsyncIterator[bytes]:
        try:
            async for bruto in self._ws:
                dados = json.loads(bruto)
                if dados.get("error"):
                    raise classificar(None, str(dados["error"]), str(dados.get("message") or ""))
                if dados.get("audio"):
                    pcm = base64.b64decode(dados["audio"])
                    self._alinhar(dados.get("alignment"))
                    self._ms += len(pcm) / BYTES_POR_MS
                    yield pcm
                if dados.get("isFinal"):
                    return
        except ConnectionClosed as erro:
            motivo = erro.rcvd.reason if erro.rcvd else ""
            raise (classificar(None, motivo.lower().replace(" ", "_"), motivo) if motivo
                   else ErroVoz("sem_conexao")) from None

    def _alinhar(self, alinhamento: dict | None) -> None:
        if not alinhamento:
            return
        inicios = alinhamento.get("charStartTimesMs") or []
        for inicio, letra in zip(inicios, alinhamento.get("chars") or []):
            self._alinhamento.append((self._ms + inicio, letra))

    def ouvido_ate(self, ms: float) -> str:
        """Texto cuja fala começou antes de `ms`, cortado na última palavra inteira."""
        dito = "".join(letra for inicio, letra in self._alinhamento if inicio < ms)
        if len(dito) < len(self._alinhamento) and not dito.endswith(" "):
            dito = dito.rpartition(" ")[0]
        return dito.strip()

    def ouvida_inteira(self, ms: float) -> bool:
        return not self._alinhamento or ms > self._alinhamento[-1][0]

    async def fechar(self) -> None:
        await self._ws.close()
