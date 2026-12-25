"""Imita o ClaudeSDKClient: cada pergunta segue um roteiro de passos."""
import asyncio
from types import SimpleNamespace

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock
from claude_agent_sdk.types import StreamEvent


def fim(texto="Pronto.", sessao="sessao-nova", **extra):
    return ResultMessage(**{"subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False,
                            "num_turns": 1, "session_id": sessao, "result": texto, **extra})


class ClienteFalso:
    """Passos: "texto", ("ferramenta", entrada) ou um ResultMessage."""

    @classmethod
    def reiniciar(cls):
        cls.roteiros, cls.abertos, cls.sessoes, cls.copias = [], [], [], []
        cls.login = {"loggedIn": True, "subscriptionType": "pro"}

    @classmethod
    def copiar(cls, sessao, title=None):
        cls.copias.append((sessao, title))
        return SimpleNamespace(session_id=f"copia-de-{sessao}")

    def __init__(self, opcoes):
        self.opcoes, self.pergunta, self.fechado, self.decisoes = opcoes, None, False, []
        self.abertos.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.fechado = True

    async def query(self, texto):
        self.pergunta = texto

    async def receive_response(self):
        roteiro = self.roteiros.pop(0) if self.roteiros else ["Oi, tudo certo por aqui.", fim()]
        for passo in roteiro:
            await asyncio.sleep(0.01)
            if isinstance(passo, str):
                yield StreamEvent("u", "s", {"type": "content_block_start", "content_block": {"type": "text"}})
                for i in range(0, len(passo), 6):
                    yield StreamEvent("u", "s", {"type": "content_block_delta", "delta": {"type": "text_delta", "text": passo[i:i + 6]}})
                yield AssistantMessage([TextBlock(passo)], "claude")
            elif isinstance(passo, tuple):
                nome, entrada = passo
                yield AssistantMessage([ToolUseBlock("t1", nome, entrada)], "claude")
                if servidor := self.opcoes.mcp_servers and self.opcoes.mcp_servers.get("jarvis"):
                    self.decisoes.append(await self._pelo_mcp(servidor, nome, entrada))
                else:
                    self.decisoes.append(await self.opcoes.can_use_tool(nome, entrada, None))
            else:
                yield passo

    async def _pelo_mcp(self, servidor, nome, entrada):
        return await FERRAMENTAS_MCP[id(servidor["instance"])][nome](entrada)


FERRAMENTAS_MCP = {}


def servidor_mcp(nome, tools):
    instancia = object.__new__(type("Instancia", (), {}))
    FERRAMENTAS_MCP[id(instancia)] = {t.name: t.handler for t in tools}
    ClienteFalso.manter = getattr(ClienteFalso, "manter", []) + [instancia]
    return {"type": "sdk", "name": nome, "instance": instancia}
