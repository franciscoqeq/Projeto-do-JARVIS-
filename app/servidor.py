"""Rotas HTTP e proteção do servidor local."""
import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

import psutil
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from . import segredos
from .agenda import FERRAMENTAS, Agenda, ErroAgenda
from .agentes import FERRAMENTAS_CENTRAL, Central
from .banco import Banco
from .cerebro import Cerebro, ErroCerebro
from .config import PASTA_WEB, Config
from .conversa import SessaoConversa
from .plano import CerebroPlano, Login
from .eleven import FRASE_TESTE, MODELOS_FALA, AjusteVoz, Eleven, ErroVoz

FAIXAS = {"velocidade": (0.7, 1.2), "estabilidade": (0.0, 1.0), "estilo": (0.0, 1.0)}


class Nucleo:
    """Estado compartilhado: configuração, banco e clientes das duas APIs."""

    def __init__(self, config: Config, banco: Banco):
        self.config, self.banco = config, banco
        self.agenda = Agenda(banco)
        self.login = Login()
        self.central = Central(banco, config.pasta_dados / "agentes", config.modelo_agentes, self.avisar)
        self.conexoes: list[SessaoConversa] = []
        self._eleven: tuple[str, Eleven] | None = None
        self._cerebro: tuple[tuple, Cerebro | CerebroPlano] | None = None
        self._antigos: list = []

    def novo_eleven(self, chave: str) -> Eleven:
        return Eleven(chave, self.config.eleven_url, self.config.eleven_ws)

    def novo_cerebro(self, chave: str | None) -> Cerebro:
        return Cerebro(chave, self.config.claude_modelo, FERRAMENTAS + FERRAMENTAS_CENTRAL, self.config.claude_url)

    def eleven(self) -> Eleven:
        chave, _ = segredos.obter("elevenlabs")
        if not chave:
            raise ErroVoz("nao_configurado")
        if self._eleven is None or self._eleven[0] != chave:
            if self._eleven:
                self._antigos.append(self._eleven[1])  # pode haver uma fala em andamento
            self._eleven = (chave, self.novo_eleven(chave))
        return self._eleven[1]

    def cerebro(self) -> Cerebro | CerebroPlano:
        modo = self.banco.preferencias()["cerebro"]
        qual = (modo, segredos.obter("claude")[0] if modo == "api" else None)
        if self._cerebro is None or self._cerebro[0] != qual:
            if self._cerebro:
                self._antigos.append(self._cerebro[1])
            novo = self.novo_cerebro(qual[1]) if modo == "api" else CerebroPlano(
                self.config.claude_modelo, self.config.pasta_dados / "cerebro", FERRAMENTAS + FERRAMENTAS_CENTRAL, self.login)
            self._cerebro = (qual, novo)
        return self._cerebro[1]

    async def avisar(self, motivo: str, texto: str) -> None:
        """Aviso de um agente, para a janela aberta por último."""
        if self.conexoes:
            await self.conexoes[-1].avisar_agente(motivo, texto)

    async def fechar(self) -> None:
        await self.central.fechar()
        atuais = [par[1] for par in (self._eleven, self._cerebro) if par]
        await asyncio.gather(*(c.fechar() for c in atuais + self._antigos), return_exceptions=True)
        self.banco.fechar()


def falha(status: int, codigo: str, mensagem: str) -> JSONResponse:
    return JSONResponse({"codigo": codigo, "mensagem": mensagem}, status)


async def corpo_json(request: Request) -> dict:
    # Exigir application/json impede que outro site envie um formulário para cá.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Envie application/json.")
    try:
        dados = await request.json()
    except ValueError:
        raise HTTPException(400, "JSON inválido.") from None
    if not isinstance(dados, dict):
        raise HTTPException(400, "JSON inválido.")
    return dados


def _chave_publica(servico: str) -> dict:
    chave, origem = segredos.obter(servico)
    return {"origem": origem, "final": chave[-4:] if chave and len(chave) >= 12 else None}


async def _estado_eleven(n: Nucleo) -> dict:
    base = {**_chave_publica("elevenlabs"), "servidor": n.config.eleven_url}
    try:
        return {**base, "estado": "conectado", **await n.eleven().conta()}
    except ErroVoz as erro:
        return {**base, "estado": erro.codigo, "mensagem": erro.mensagem}


async def _estado_claude(n: Nucleo) -> dict:
    modo = n.banco.preferencias()["cerebro"]
    base = {**_chave_publica("claude"), "modelo": n.config.claude_modelo, "modo": modo}
    try:
        dados = await n.cerebro().verificar()
        return {**base, "estado": "conectado", "plano": (dados or {}).get("subscriptionType")}
    except ErroCerebro as erro:
        return {**base, "estado": erro.codigo, "mensagem": erro.mensagem}


async def estado(request: Request) -> JSONResponse:
    n: Nucleo = request.app.state.nucleo
    n.login.esquecer()
    eleven, claude = await asyncio.gather(_estado_eleven(n), _estado_claude(n))
    return JSONResponse({"elevenlabs": eleven, "claude": claude, "uso": _uso(n)})


def _maquina() -> dict:
    # cpu_percent sem intervalo mede desde a chamada anterior; a primeira é feita na abertura.
    return {"cpu": psutil.cpu_percent(), "ram": psutil.virtual_memory().percent,
            "disco": psutil.disk_usage(Path.home().anchor).percent}


async def painel(request: Request) -> JSONResponse:
    n: Nucleo = request.app.state.nucleo
    return JSONResponse({"maquina": _maquina(), "memoria": n.banco.resumo(), "uso": _uso(n),
                         "lembretes": n.agenda.lembretes(), "pedidos": n.central.pedidos(),
                         "agentes": [{c: a[c] for c in ("id", "nome", "estado", "passo", "terminou_em")}
                                     for a in n.central.listar()]})


def _uso(n: Nucleo) -> dict:
    return {**n.banco.uso_hoje(), "limite_caracteres": n.config.limite_caracteres_dia,
            "limite_segundos_mic": n.config.limite_segundos_mic_dia}


async def salvar_chave(request: Request) -> JSONResponse:
    n: Nucleo = request.app.state.nucleo
    servico = request.path_params["servico"]
    if servico not in segredos.NOMES:
        raise HTTPException(404)
    chave = str((await corpo_json(request)).get("chave") or "").strip()
    if not 8 <= len(chave) <= 300 or not chave.isascii() or any(c.isspace() for c in chave):
        return falha(400, "chave_malformada", "Isso não parece uma API Key. Cole a chave inteira, sem espaços.")
    if segredos.obter(servico)[1] == "ambiente":
        return falha(409, "chave_no_ambiente",
                     f"A chave está definida na variável {segredos.NOMES[servico]}, que tem prioridade. Altere-a lá.")
    cliente = n.novo_eleven(chave) if servico == "elevenlabs" else n.novo_cerebro(chave)
    try:  # só guarda depois que o serviço aceitou a chave
        try:
            await (cliente.conta() if servico == "elevenlabs" else cliente.verificar())
        except ErroCerebro as erro:
            if erro.codigo != "sem_creditos":  # a chave é boa; o estado avisa que faltam créditos
                raise
        segredos.guardar(servico, chave)
        if servico == "elevenlabs" and (voz := n.banco.preferencias()["voice_id"]):
            try:
                await cliente.voz(voz)
            except ErroVoz as erro:
                if erro.codigo == "voz_inexistente":  # a chave é de outra conta
                    n.banco.salvar_preferencias({"voice_id": None, "voz_nome": None})
    except (ErroVoz, ErroCerebro) as erro:
        return falha(400, erro.codigo, erro.mensagem)
    except segredos.CofreIndisponivel:
        return falha(500, "cofre_indisponivel", "O cofre de credenciais do sistema não está disponível. "
                                                f"Use a variável {segredos.NOMES[servico]}.")
    finally:
        await cliente.fechar()
    return await estado(request)


async def remover_chave(request: Request) -> JSONResponse:
    servico = request.path_params["servico"]
    if servico not in segredos.NOMES:
        raise HTTPException(404)
    if segredos.obter(servico)[1] == "ambiente":
        return falha(409, "chave_no_ambiente",
                     f"A chave está na variável {segredos.NOMES[servico]}. Remova-a do ambiente.")
    try:
        segredos.remover(servico)
    except segredos.CofreIndisponivel:
        return falha(500, "cofre_indisponivel", "Não consegui acessar o cofre de credenciais do sistema.")
    return await estado(request)


async def vozes(request: Request) -> JSONResponse:
    busca = request.query_params.get("busca", "").strip()[:80]
    try:
        return JSONResponse({"vozes": await request.app.state.nucleo.eleven().vozes(busca)})
    except ErroVoz as erro:
        return falha(400, erro.codigo, erro.mensagem)


def _validar_ajustes(dados: dict) -> dict:
    novos = {}
    for nome, (minimo, maximo) in FAIXAS.items():
        if nome in dados:
            valor = dados[nome]
            if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not minimo <= valor <= maximo:
                raise HTTPException(400, f"{nome} precisa estar entre {minimo} e {maximo}.")
            novos[nome] = round(float(valor), 2)
    if "modelo" in dados:
        if dados["modelo"] not in MODELOS_FALA:
            raise HTTPException(400, "Modelo de fala desconhecido.")
        novos["modelo"] = dados["modelo"]
    if "resposta_falada" in dados:
        if not isinstance(dados["resposta_falada"], bool):
            raise HTTPException(400, "resposta_falada precisa ser verdadeiro ou falso.")
        novos["resposta_falada"] = dados["resposta_falada"]
    if "cerebro" in dados:
        if dados["cerebro"] not in ("plano", "api"):
            raise HTTPException(400, "cerebro precisa ser 'plano' ou 'api'.")
        novos["cerebro"] = dados["cerebro"]
    return novos


async def _voz_permitida(n: Nucleo, dados: dict) -> dict | JSONResponse:
    """Confirma que a voz existe na conta e, se for clonada, que há autorização."""
    voz = await n.eleven().voz(str(dados["voice_id"]))
    if voz["clonada"] and dados.get("autorizacao") is not True:
        return falha(409, "confirmar_autorizacao",
                     f"“{voz['nome']}” é uma voz clonada. Confirme que a pessoa dona da voz autorizou este uso.")
    return voz


async def ler_preferencias(request: Request) -> JSONResponse:
    return JSONResponse({**request.app.state.nucleo.banco.preferencias(), "modelos": MODELOS_FALA})


async def salvar_preferencias(request: Request) -> JSONResponse:
    n: Nucleo = request.app.state.nucleo
    dados = await corpo_json(request)
    novos = _validar_ajustes(dados)
    if dados.get("voice_id"):
        try:
            voz = await _voz_permitida(n, dados)
        except ErroVoz as erro:
            return falha(400, erro.codigo, erro.mensagem)
        if isinstance(voz, JSONResponse):
            return voz
        novos |= {"voice_id": voz["voice_id"], "voz_nome": voz["nome"]}
    return JSONResponse({**n.banco.salvar_preferencias(novos), "modelos": MODELOS_FALA})


async def testar_voz(request: Request) -> Response:
    n: Nucleo = request.app.state.nucleo
    dados = await corpo_json(request)
    p = {**n.banco.preferencias(), **_validar_ajustes(dados)}
    try:
        if dados.get("voice_id") and dados["voice_id"] != p["voice_id"]:
            voz = await _voz_permitida(n, dados)
            if isinstance(voz, JSONResponse):
                return voz
            p["voice_id"] = voz["voice_id"]
        if not p["voice_id"]:
            return falha(400, "sem_voz", "Escolha uma voz para testar.")
        if n.banco.uso_hoje()["caracteres"] + len(FRASE_TESTE) > n.config.limite_caracteres_dia:
            return falha(429, "limite_fala", "O limite diário de fala foi atingido.")
        audio = await n.eleven().amostra(AjusteVoz.das_preferencias(p))
        n.banco.somar_uso(caracteres=len(FRASE_TESTE))
    except ErroVoz as erro:
        return falha(400, erro.codigo, erro.mensagem)
    return Response(audio, media_type="audio/mpeg")


async def consentimento(request: Request) -> JSONResponse:
    quando = time.time() if request.method == "POST" else None
    return JSONResponse(request.app.state.nucleo.banco.salvar_preferencias({"consentimento_em": quando}))


async def listar_conversas(request: Request) -> JSONResponse:
    return JSONResponse({"conversas": request.app.state.nucleo.banco.conversas()})


async def uma_conversa(request: Request) -> Response:
    banco, cid = request.app.state.nucleo.banco, request.path_params["id"]
    if request.method == "DELETE":
        return Response(status_code=204) if banco.apagar_conversa(cid) else falha(404, "nao_existe", "Conversa não encontrada.")
    conversa = banco.conversa(cid)
    if not conversa:
        return falha(404, "nao_existe", "Conversa não encontrada.")
    return JSONResponse({**conversa, "mensagens": banco.mensagens(cid)})


async def itens(request: Request) -> JSONResponse:
    agenda = request.app.state.nucleo.agenda
    if request.method == "POST":
        return JSONResponse(agenda.criar(await corpo_json(request)), 201)
    return JSONResponse(agenda.da_tela())


async def um_item(request: Request) -> JSONResponse:
    agenda, iid = request.app.state.nucleo.agenda, request.path_params["id"]
    if request.method == "DELETE":
        return JSONResponse(agenda.apagar(iid))
    return JSONResponse(agenda.alterar(iid, await corpo_json(request)))


async def restaurar_item(request: Request) -> JSONResponse:
    return JSONResponse(request.app.state.nucleo.agenda.restaurar(request.path_params["id"]))


async def dispensar_lembrete(request: Request) -> JSONResponse:
    minutos = (await corpo_json(request)).get("adiar_minutos")
    if minutos is not None and (type(minutos) is not int or not 1 <= minutos <= 1440):
        raise HTTPException(400, "adiar_minutos precisa estar entre 1 e 1440.")
    return JSONResponse(request.app.state.nucleo.agenda.dispensar_lembrete(request.path_params["id"], minutos))


async def agentes(request: Request) -> JSONResponse:
    central = request.app.state.nucleo.central
    if request.method == "POST":
        dados = await corpo_json(request)
        return JSONResponse(central.criar(dados.get("nome"), dados.get("papel")), 201)
    await asyncio.to_thread(central.sincronizar)
    return JSONResponse({"agentes": central.listar()})


async def um_agente(request: Request) -> Response:
    central, aid = request.app.state.nucleo.central, request.path_params["id"]
    if request.method == "DELETE":
        central.ocultar(aid)
        return Response(status_code=204)
    return JSONResponse(central.ver(aid))


async def ordem_agente(request: Request) -> JSONResponse:
    dados = await corpo_json(request)
    return JSONResponse(request.app.state.nucleo.central.ordenar(request.path_params["id"], dados.get("ordem")))


async def parar_agente(request: Request) -> JSONResponse:
    return JSONResponse(await request.app.state.nucleo.central.parar(request.path_params["id"]))


async def responder_pedido(request: Request) -> Response:
    dados = await corpo_json(request)
    if not isinstance(dados.get("permitir"), bool):
        raise HTTPException(400, "permitir precisa ser verdadeiro ou falso.")
    request.app.state.nucleo.central.responder_pedido(
        request.path_params["id"], dados["permitir"], dados.get("liberar_edicoes") is True)
    return Response(status_code=204)


async def ao_vivo(ws: WebSocket) -> None:
    await SessaoConversa(ws, ws.app.state.nucleo).executar()


class Protecao:
    """Aceita só o próprio computador e só páginas servidas por este servidor.

    Barra DNS rebinding (Host) e outros sites abertos no navegador (Origin).
    """

    def __init__(self, app, config: Config):
        self._app = app
        self._hosts = {f"{nome}:{config.porta}" for nome in ("127.0.0.1", "localhost")}
        self._cabecalhos = [
            (b"content-security-policy", (
                "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                f"media-src blob:; connect-src 'self' {config.eleven_ws}; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'").encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", b"microphone=(self), camera=(), geolocation=()"),
            (b"cache-control", b"no-store"),
        ]

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self._app(scope, receive, send)
        cab = {k: v.decode("latin-1") for k, v in scope["headers"]}
        host, origem = cab.get(b"host", ""), cab.get(b"origin")
        leitura = scope["type"] == "http" and scope["method"] in ("GET", "HEAD")
        permitido = host in self._hosts and (origem == f"http://{host}" or (leitura and origem is None))
        if not permitido:
            if scope["type"] == "websocket":
                await receive()
                return await send({"type": "websocket.close", "code": 1008})
            return await falha(403, "origem_recusada", "Pedido recusado.")(scope, receive, send)

        async def enviar(mensagem):
            if mensagem["type"] == "http.response.start":
                nossos = {nome for nome, _ in self._cabecalhos}
                mensagem["headers"] = [par for par in mensagem.get("headers", []) if par[0].lower() not in nossos] + self._cabecalhos
            await send(mensagem)

        await self._app(scope, receive, enviar)


async def _erro_http(_: Request, erro: HTTPException) -> JSONResponse:
    return falha(erro.status_code, "pedido_invalido", str(erro.detail))


async def _erro_agenda(_: Request, erro: ErroAgenda) -> JSONResponse:
    return falha(400, "agenda", str(erro))


def criar_app(config: Config, banco: Banco | None = None) -> Protecao:
    nucleo = Nucleo(config, banco or Banco(config.pasta_dados / "dados.db"))

    @asynccontextmanager
    async def ciclo(_):
        psutil.cpu_percent()
        yield
        await nucleo.fechar()

    app = Starlette(lifespan=ciclo, exception_handlers={HTTPException: _erro_http, ErroAgenda: _erro_agenda}, routes=[
        Route("/api/estado", estado),
        Route("/api/painel", painel),
        Route("/api/chaves/{servico}", salvar_chave, methods=["PUT"]),
        Route("/api/chaves/{servico}", remover_chave, methods=["DELETE"]),
        Route("/api/vozes", vozes),
        Route("/api/voz/testar", testar_voz, methods=["POST"]),
        Route("/api/preferencias", ler_preferencias),
        Route("/api/preferencias", salvar_preferencias, methods=["PUT"]),
        Route("/api/consentimento", consentimento, methods=["POST", "DELETE"]),
        Route("/api/conversas", listar_conversas),
        Route("/api/conversas/{id:int}", uma_conversa, methods=["GET", "DELETE"]),
        Route("/api/itens", itens, methods=["GET", "POST"]),
        Route("/api/itens/{id:int}", um_item, methods=["PATCH", "DELETE"]),
        Route("/api/itens/{id:int}/restaurar", restaurar_item, methods=["POST"]),
        Route("/api/itens/{id:int}/lembrete", dispensar_lembrete, methods=["POST"]),
        Route("/api/agentes", agentes, methods=["GET", "POST"]),
        Route("/api/agentes/{id:int}", um_agente, methods=["GET", "DELETE"]),
        Route("/api/agentes/{id:int}/ordem", ordem_agente, methods=["POST"]),
        Route("/api/agentes/{id:int}/parar", parar_agente, methods=["POST"]),
        Route("/api/pedidos/{id:int}", responder_pedido, methods=["POST"]),
        WebSocketRoute("/ao-vivo", ao_vivo),
        Mount("/", StaticFiles(directory=PASTA_WEB, html=True)),
    ])
    app.state.nucleo = nucleo
    return Protecao(app, config)
