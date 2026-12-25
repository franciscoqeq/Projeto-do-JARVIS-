"""Claude pelo plano do usuário, por meio do Claude Code instalado neste computador.

O login é do próprio Claude Code (`claude auth login`): este aplicativo não vê, não
guarda e não repassa essa credencial. Serve para uso pessoal; para distribuir o
Jarvis a outras pessoas, use a API paga (preferência "api").
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from claude_agent_sdk import (ClaudeAgentOptions, ClaudeSDKClient, ClaudeSDKError, ResultMessage, SdkMcpTool,
                              create_sdk_mcp_server)
from claude_agent_sdk.types import StreamEvent

from .cerebro import MAX_RODADAS, SISTEMA, SISTEMA_FALADO, ErroCerebro

registro = logging.getLogger("assistente.plano")
Usar = Callable[[str, dict], Awaitable[tuple[str, bool]]]
OCIOSO = 10 * 60  # segundos com o processo pronto sem uso antes de liberar a memória


def executavel() -> str | None:
    """Claude Code instalado pelo usuário. None faz o SDK usar o que vem com ele."""
    local = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    return str(local) if local.is_file() else shutil.which("claude")


def isolar_ambiente() -> None:
    """Tira do ambiente o que faria o Claude Code usar outra credencial que não o login do usuário."""
    for nome in list(os.environ):
        if nome.startswith(("CLAUDE", "ANTHROPIC_")):
            del os.environ[nome]


def traduzir(resultado: ResultMessage | None = None, erro: Exception | None = None) -> ErroCerebro:
    texto = " ".join(filter(None, [resultado and resultado.result, *(resultado and resultado.errors or []),
                                   str(erro or "")])).lower()
    status = resultado.api_error_status if resultado else None
    registro.warning("Claude Code falhou: status=%s motivo=%s %s", status,
                     resultado and (resultado.terminal_reason or resultado.subtype), type(erro).__name__ if erro else "")
    if resultado and resultado.stop_reason == "refusal":
        return ErroCerebro("recusado")
    if status in (401, 403) or "/login" in texto or "not logged in" in texto or "authentication" in texto:
        return ErroCerebro("sem_login")
    if status == 429 or "limit" in texto:
        return ErroCerebro("limite_plano")
    if status and status >= 500:
        return ErroCerebro("indisponivel")
    if "connect" in texto or "network" in texto:
        return ErroCerebro("sem_conexao")
    return ErroCerebro("plano_falhou")


class Login:
    """Consulta `claude auth status`, com memória curta para não abrir um processo por clique."""

    def __init__(self):
        self._visto: tuple[float, dict] | None = None

    def esquecer(self) -> None:
        self._visto = None

    async def consultar(self) -> dict:
        if self._visto and time.monotonic() - self._visto[0] < 20:
            return self._visto[1]
        exe = executavel()
        if not exe:
            raise ErroCerebro("sem_claude_code")
        try:
            r = await asyncio.to_thread(subprocess.run, [exe, "auth", "status"], capture_output=True, timeout=20,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            dados = json.loads(r.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as erro:
            raise traduzir(erro=erro) from None
        self._visto = (time.monotonic(), dados)
        return dados


class _Vivo:
    """Um processo do Claude Code já iniciado, à espera de uma única pergunta.

    Tudo acontece numa só tarefa porque o SDK exige abrir e fechar no mesmo contexto.
    """

    def __init__(self, opcoes: ClaudeAgentOptions):
        self._opcoes = opcoes
        self._pergunta: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._saida: asyncio.Queue = asyncio.Queue()
        self.criado = time.monotonic()
        self.tarefa = asyncio.create_task(self._rodar())

    async def _rodar(self) -> None:
        try:
            async with ClaudeSDKClient(self._opcoes) as cliente:
                texto = await asyncio.wait_for(asyncio.shield(self._pergunta), OCIOSO)
                await cliente.query(texto)
                async for mensagem in cliente.receive_response():
                    self._saida.put_nowait(mensagem)
        except TimeoutError:
            pass  # ninguém perguntou nada
        except (ClaudeSDKError, OSError) as erro:
            self._saida.put_nowait(erro)
        finally:
            self._saida.put_nowait(None)

    @property
    def disponivel(self) -> bool:
        return not self.tarefa.done() and time.monotonic() - self.criado < OCIOSO - 5

    async def perguntar(self, texto: str) -> AsyncIterator:
        self._pergunta.set_result(texto)
        while (item := await self._saida.get()) is not None:
            yield item

    async def fechar(self) -> None:
        self.tarefa.cancel()
        await asyncio.gather(self.tarefa, return_exceptions=True)


def montar_pergunta(mensagens: list[dict], falada: bool, situacao: str) -> str:
    """O histórico vem do banco do Jarvis, que sabe o que foi interrompido; o processo não guarda nada."""
    *anteriores, ultima = mensagens
    falas = "\n".join(f"{'Usuário' if m['role'] == 'user' else 'Jarvis'}: {m['content']}" for m in anteriores)
    partes = [f"<situacao>\n{situacao}\n</situacao>"]
    if falada:
        partes.append(f"<voz>\n{SISTEMA_FALADO.removeprefix(SISTEMA).strip()}\n</voz>")
    if falas:
        partes.append(f"<conversa_ate_aqui>\n{falas}\n</conversa_ate_aqui>")
    return "\n\n".join([*partes, f"Mensagem do usuário, a responder agora:\n{ultima['content']}"])


class CerebroPlano:
    """Mesma interface de Cerebro.responder."""

    def __init__(self, modelo: str, pasta: Path, ferramentas: list[dict], login: Login):
        self.modelo, self._pasta, self._ferramentas, self._login = modelo, pasta, ferramentas, login
        self._pronto: tuple[_Vivo, dict] | None = None

    async def fechar(self) -> None:
        if self._pronto:
            vivo, self._pronto = self._pronto[0], None
            await vivo.fechar()

    async def verificar(self) -> dict:
        dados = await self._login.consultar()
        if not dados.get("loggedIn"):
            raise ErroCerebro("sem_login")
        return dados

    def aquecer(self) -> None:
        """Deixa um processo aberto: ligar o Claude Code é a parte lenta da resposta."""
        if not self._pronto or not self._pronto[0].disponivel:
            self._pronto = self._novo()

    def _novo(self) -> tuple[_Vivo, dict]:
        ligacao: dict[str, Usar] = {}  # preenchida quando a pergunta chega

        def ferramenta(f: dict) -> SdkMcpTool:
            async def rodar(entrada: dict) -> dict:
                texto, erro = await ligacao["usar"](f["name"], entrada)
                return {"content": [{"type": "text", "text": texto}], "is_error": erro}
            return SdkMcpTool(name=f["name"], description=f["description"], input_schema=f["input_schema"], handler=rodar)

        self._pasta.mkdir(parents=True, exist_ok=True)
        return _Vivo(ClaudeAgentOptions(
            model=self.modelo, effort="low", system_prompt=SISTEMA, max_turns=MAX_RODADAS,
            tools=[],  # nenhuma ferramenta do Claude Code: só as do Jarvis
            mcp_servers={"jarvis": create_sdk_mcp_server("jarvis", tools=[ferramenta(f) for f in self._ferramentas])},
            allowed_tools=[f"mcp__jarvis__{f['name']}" for f in self._ferramentas],
            strict_mcp_config=True, setting_sources=[], permission_mode="dontAsk", include_partial_messages=True,
            cwd=self._pasta, cli_path=executavel(), extra_args={"no-session-persistence": None},
            stderr=lambda linha: registro.debug("claude: %s", linha))), ligacao

    async def responder(self, mensagens: list[dict], falada: bool, situacao: str, usar: Usar) -> AsyncIterator[str]:
        self.aquecer()
        (vivo, ligacao), self._pronto = self._pronto, None
        ligacao["usar"] = usar
        resultado, escreveu = None, False
        try:
            async for m in vivo.perguntar(montar_pergunta(mensagens, falada, situacao)):
                if isinstance(m, Exception):
                    raise traduzir(erro=m)
                if isinstance(m, ResultMessage):
                    resultado = m
                elif isinstance(m, StreamEvent):
                    bloco, delta = m.event.get("content_block") or {}, m.event.get("delta") or {}
                    if bloco.get("type") == "text" and escreveu:
                        yield " "
                    elif delta.get("type") == "text_delta":
                        escreveu = True
                        yield delta["text"]
            if resultado is None or (resultado.is_error and resultado.subtype != "error_max_turns"):
                self._login.esquecer()
                raise traduzir(resultado)
        finally:
            await vivo.fechar()
            self.aquecer()
