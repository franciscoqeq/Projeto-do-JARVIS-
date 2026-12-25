"""Uma conversa ao vivo: um WebSocket com o navegador, uma resposta por vez.

Quadros binários enviados ao navegador: 4 bytes com o id da resposta
(uint32, little-endian) seguidos de PCM 16 bits mono a 24 kHz.
"""
import asyncio
import logging
import struct
from collections.abc import AsyncIterator
import time
from collections import deque
from contextlib import aclosing
from dataclasses import dataclass

from starlette.websockets import WebSocket, WebSocketDisconnect

from .agenda import ACOES, ErroAgenda, executar, situacao
from .agentes import FERRAMENTAS_CENTRAL, decisao_falada, executar_central, situacao_agentes
from .cerebro import ErroCerebro
from .eleven import AjusteVoz, ErroVoz, Fala
from .frases import Segmentador

registro = logging.getLogger("assistente.conversa")
MENSAGENS_NO_CONTEXTO = 40
DA_CENTRAL = {f["name"] for f in FERRAMENTAS_CENTRAL}


@dataclass
class Resposta:
    id: int
    conversa_id: int
    origem: str
    texto: str = ""
    fala: Fala | None = None
    mensagem_id: int | None = None
    ms_ouvidos: float = 0.0


def montar_contexto(mensagens: list[dict]) -> list[dict]:
    """Histórico para o modelo. De uma fala interrompida entra só o que foi ouvido."""
    contexto = []
    for m in mensagens[-MENSAGENS_NO_CONTEXTO:]:
        texto = m["texto"] if m["ouvido"] is None else m["ouvido"]
        if not texto:
            continue
        if m["interrompida"]:
            texto = texto.rstrip(" .") + "…"
        if contexto and contexto[-1]["role"] == m["papel"]:
            contexto[-1]["content"] += "\n" + texto
        else:
            contexto.append({"role": m["papel"], "content": texto})
    while contexto and contexto[0]["role"] != "user":
        contexto.pop(0)
    return contexto


class SessaoConversa:
    def __init__(self, ws: WebSocket, nucleo):
        self._ws, self._nucleo = ws, nucleo
        self._banco, self._config = nucleo.banco, nucleo.config
        self._trava = asyncio.Lock()
        self._tarefa: asyncio.Task | None = None
        self._resposta: Resposta | None = None
        self._proximo_id = 1
        self._envios: deque[float] = deque()
        self._mic: tuple[float, int] | None = None  # (início, máximo de segundos)
        self._anuncios: dict[int, str] = {}

    async def _enviar(self, tipo: str, **dados) -> None:
        async with self._trava:
            await self._ws.send_json({"tipo": tipo, **dados})

    async def _enviar_audio(self, resposta_id: int, pcm: bytes) -> None:
        async with self._trava:
            await self._ws.send_bytes(struct.pack("<I", resposta_id) + pcm)

    async def executar(self) -> None:
        await self._ws.accept()
        self._nucleo.conexoes.append(self)
        try:
            while True:
                dados = await self._ws.receive_json()
                if not isinstance(dados, dict):
                    continue
                match dados.get("tipo"):
                    case "mensagem":
                        await self._receber_mensagem(dados)
                    case "interromper":
                        await self._interromper(dados.get("ms_ouvidos"))
                    case "iniciar_voz":
                        await self._iniciar_voz()
                    case "encerrar_voz":
                        self._encerrar_mic()
                    case "anunciar":
                        await self._anunciar(dados)
        except (WebSocketDisconnect, ValueError, KeyError):
            pass  # navegador saiu ou mandou algo que não é JSON
        finally:
            self._nucleo.conexoes.remove(self)
            self._encerrar_mic()
            await self._interromper(None)

    # --- microfone -------------------------------------------------------
    async def _iniciar_voz(self) -> None:
        self._encerrar_mic()
        if not self._banco.preferencias()["consentimento_em"]:
            return await self._enviar("erro_voz", codigo="sem_consentimento",
                                      mensagem="Autorize o uso do microfone antes de começar.")
        restante = int(self._config.limite_segundos_mic_dia - self._banco.uso_hoje()["segundos_mic"])
        if restante < 10:
            return await self._enviar("erro_voz", codigo="limite_microfone",
                                      mensagem="O limite diário de uso do microfone foi atingido. "
                                               "Você ainda pode conversar por texto.")
        segundos = min(self._config.limite_segundos_sessao, restante)
        try:
            eleven = self._nucleo.eleven()
            token = await eleven.token_escuta(segundos)
        except ErroVoz as erro:
            return await self._enviar("erro_voz", codigo=erro.codigo, mensagem=erro.mensagem)
        self._mic = (time.monotonic(), segundos)
        await self._enviar("voz_pronta", url=eleven.url_escuta(token), segundos=segundos)

    def _encerrar_mic(self) -> None:
        if self._mic:
            inicio, maximo = self._mic
            self._mic = None
            self._banco.somar_uso(segundos_mic=min(time.monotonic() - inicio, maximo))

    # --- mensagens -------------------------------------------------------
    async def _receber_mensagem(self, dados: dict) -> None:
        texto = str(dados.get("texto") or "").strip()
        if not texto:
            return
        if len(texto) > self._config.tamanho_max_mensagem:
            return await self._enviar("erro", codigo="mensagem_longa", mensagem=(
                f"A mensagem passa de {self._config.tamanho_max_mensagem} caracteres. Divida em partes."))
        agora = time.monotonic()
        while self._envios and agora - self._envios[0] > 60:
            self._envios.popleft()
        if len(self._envios) >= self._config.limite_mensagens_minuto:
            return await self._enviar("erro", codigo="limite_mensagens",
                                      mensagem="Muitas mensagens em um minuto. Espere um pouco e continue.")
        self._envios.append(agora)

        await self._interromper(dados.get("ms_ouvidos"))
        origem = "voz" if dados.get("origem") == "voz" else "texto"
        conversa_id = dados.get("conversa_id")
        conversa = self._banco.conversa(conversa_id) if isinstance(conversa_id, int) else None
        if conversa is None:
            conversa = self._banco.criar_conversa(texto)
        self._banco.adicionar_mensagem(conversa["id"], "user", texto, origem)
        await self._comecar(conversa, origem, bool(dados.get("falar")), self._decidir_pedido(texto))

    async def _comecar(self, conversa: dict, origem: str, falar: bool, pronto: str | None = None) -> None:
        """Inicia uma resposta do Claude ou, com `pronto`, diz um texto já definido."""
        resposta = Resposta(self._proximo_id, conversa["id"], origem)
        self._proximo_id += 1
        self._resposta = resposta
        await self._enviar("inicio", resposta_id=resposta.id, conversa_id=conversa["id"],
                           titulo=conversa["titulo"])
        self._tarefa = asyncio.create_task(self._responder(resposta, falar, pronto))

    def _decidir_pedido(self, texto: str) -> str | None:
        """"Autorizo" e "não autorizo" respondem ao pedido de um agente sem passar pelo modelo."""
        permitir, central = decisao_falada(texto), self._nucleo.central
        pedidos = central.pedidos() if permitir is not None else []
        if not pedidos:
            return None
        if len(pedidos) > 1:
            return "Há mais de um agente esperando autorização. Responda cada pedido na tela."
        if pedidos[0]["segundos"] < 1.5:
            return "Esse pedido acabou de chegar. Veja na tela o que é e responda de novo."
        central.responder_pedido(pedidos[0]["id"], permitir)
        return f"Autorizado. {pedidos[0]['agente']} vai continuar." if permitir else f"Certo, não deixei {pedidos[0]['agente']} fazer isso."

    # --- avisos dos agentes ----------------------------------------------
    async def avisar_agente(self, motivo: str, texto: str) -> None:
        """Oferece o aviso ao navegador, que pede para dizê-lo quando ninguém estiver falando."""
        numero = max(self._anuncios, default=0) + 1
        self._anuncios[numero] = texto
        await self._avisar("anuncio", None, texto, None, id=numero, motivo=motivo)

    async def _anunciar(self, dados: dict) -> None:
        texto = self._anuncios.pop(dados.get("id"), None)
        if not texto:
            return
        await self._interromper(dados.get("ms_ouvidos"))
        conversa_id = dados.get("conversa_id")
        conversa = self._banco.conversa(conversa_id) if isinstance(conversa_id, int) else None
        await self._comecar(conversa or self._banco.criar_conversa("Avisos dos agentes"),
                            "voz" if dados.get("falar") else "texto", bool(dados.get("falar")), texto)

    async def _interromper(self, ms_ouvidos) -> None:
        resposta, tarefa = self._resposta, self._tarefa
        self._resposta = self._tarefa = None
        if resposta is None:
            return
        ms = float(ms_ouvidos) if isinstance(ms_ouvidos, (int, float)) else None
        if tarefa and not tarefa.done():
            resposta.ms_ouvidos = ms or 0.0
            tarefa.cancel()
            await asyncio.gather(tarefa, return_exceptions=True)
        elif ms is not None and resposta.fala and resposta.mensagem_id:
            # A resposta já estava pronta, mas talvez ainda tocasse no navegador.
            if not resposta.fala.ouvida_inteira(ms):
                self._banco.marcar_interrompida(resposta.mensagem_id, resposta.fala.ouvido_ate(ms))

    def _fonte(self, r: Resposta, falar: bool, pronto: str | None) -> AsyncIterator[str]:
        if pronto is not None:
            async def dizer():
                yield pronto
            return dizer()
        n = self._nucleo
        return n.cerebro().responder(montar_contexto(self._banco.mensagens(r.conversa_id)), falar,
                                     f"{situacao(n.agenda)}\n\n{situacao_agentes(n.central)}", self._usar)

    async def _responder(self, r: Resposta, falar: bool, pronto: str | None) -> None:
        interrompida = False
        try:
            preferencias = self._banco.preferencias()
            falar = falar and preferencias["resposta_falada"]
            fonte = self._fonte(r, falar, pronto)
            voz = _Locutor(self, r, preferencias) if falar else None
            try:
                async with aclosing(fonte) as pedacos:
                    async for pedaco in pedacos:
                        r.texto += pedaco
                        await self._enviar("texto", resposta_id=r.id, delta=pedaco)
                        if voz:
                            await voz.adicionar(pedaco)
                if voz:
                    await voz.concluir()
            finally:
                if voz:
                    await voz.fechar()
        except asyncio.CancelledError:
            interrompida = True
        except ErroCerebro as erro:
            await self._avisar("erro", erro.codigo, erro.mensagem, r.id)
        except (WebSocketDisconnect, RuntimeError):
            interrompida = True  # o navegador saiu no meio da resposta
        except Exception:
            registro.exception("Falha inesperada ao responder")
            await self._avisar("erro", "interno", "Algo deu errado ao gerar a resposta. Tente de novo.", r.id)

        if r.texto:
            ouvido = r.fala.ouvido_ate(r.ms_ouvidos) if interrompida and r.fala else None
            r.mensagem_id = self._banco.adicionar_mensagem(
                r.conversa_id, "assistant", r.texto, r.origem, ouvido, interrompida)
        await self._avisar("fim", None, None, r.id, interrompida=interrompida)

    async def _usar(self, nome: str, dados: dict) -> tuple[str, bool]:
        """Executa uma ferramenta pedida pelo Claude e mostra o resultado na tela."""
        try:
            if nome in DA_CENTRAL:
                texto = await executar_central(self._nucleo.central, nome, dados)
                await self._enviar("agentes")
                return texto, False
            texto, item = executar(self._nucleo.agenda, nome, dados)
        except ErroAgenda as erro:
            return str(erro), True
        if item:
            acao = ACOES[nome]
            if "concluido" in dados:
                acao = "concluido" if dados["concluido"] else "reaberto"
            await self._enviar("acao", acao=acao, item=item)
        return texto, False

    async def _avisar(self, tipo, codigo, mensagem, resposta_id, **extra) -> None:
        try:
            await self._enviar(tipo, codigo=codigo, mensagem=mensagem, resposta_id=resposta_id, **extra)
        except (WebSocketDisconnect, RuntimeError):
            pass


class _Locutor:
    """Fala a resposta em paralelo ao texto. Se a voz falhar, o texto continua."""

    def __init__(self, sessao: SessaoConversa, resposta: Resposta, preferencias: dict):
        self._s, self._r = sessao, resposta
        self._seg = Segmentador()
        self._fila: asyncio.Queue[str | None] = asyncio.Queue()
        self._tarefa = asyncio.create_task(self._rodar(preferencias))

    async def adicionar(self, pedaco: str) -> None:
        for frase in self._seg.adicionar(pedaco):
            self._fila.put_nowait(frase)

    async def concluir(self) -> None:
        if resto := self._seg.final():
            self._fila.put_nowait(resto)
        self._fila.put_nowait(None)
        await self._tarefa

    async def fechar(self) -> None:
        self._tarefa.cancel()
        await asyncio.gather(self._tarefa, return_exceptions=True)

    async def _rodar(self, preferencias: dict) -> None:
        try:
            if not preferencias["voice_id"]:
                return await self._s._avisar("aviso", "sem_voz", "Escolha uma voz em Configurações de Voz "
                                             "para ouvir as respostas.", self._r.id)
            fala = await self._s._nucleo.eleven().abrir_fala(AjusteVoz.das_preferencias(preferencias))
            self._r.fala = fala
            envio = asyncio.create_task(self._mandar_frases(fala))
            try:
                async with aclosing(fala.audios()) as audios:
                    async for pcm in audios:
                        await self._s._enviar_audio(self._r.id, pcm)
            finally:
                envio.cancel()
                await asyncio.gather(envio, return_exceptions=True)
                await fala.fechar()
        except ErroVoz as erro:
            self._r.fala = None  # o usuário vai ler, não ouvir
            await self._s._avisar("aviso", erro.codigo, erro.mensagem, self._r.id)

    async def _mandar_frases(self, fala: Fala) -> None:
        banco, limite = self._s._banco, self._s._config.limite_caracteres_dia
        while (frase := await self._fila.get()) is not None:
            if banco.uso_hoje()["caracteres"] + len(frase) > limite:
                await self._s._avisar("aviso", "limite_fala", "O limite diário de fala foi atingido. "
                                      "As respostas continuam em texto.", self._r.id)
                break
            banco.somar_uso(caracteres=len(frase))
            await fala.enviar(frase)
        await fala.terminar()
