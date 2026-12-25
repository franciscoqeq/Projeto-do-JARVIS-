import asyncio
import socket
from types import SimpleNamespace

import httpx
import keyring
import pytest
import pytest_asyncio
import uvicorn
from keyring.backend import KeyringBackend
from websockets.asyncio.client import connect

from app.banco import Banco
from app.config import Config
from app.servidor import criar_app

from .falsos import CHAVE_BOA, CHAVE_CLAUDE, Falsos


class CofreDeTeste(KeyringBackend):
    """Fica só na memória: os testes nunca tocam no cofre real do usuário."""
    priority = 1

    def __init__(self):
        super().__init__()
        self.itens = {}

    def get_password(self, servico, nome):
        return self.itens.get(nome)

    def set_password(self, servico, nome, valor):
        self.itens[nome] = valor

    def delete_password(self, servico, nome):
        self.itens.pop(nome, None)


@pytest.fixture(autouse=True)
def cofre(monkeypatch):
    for nome in ("ELEVENLABS_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(nome, raising=False)
    anterior, novo = keyring.get_keyring(), CofreDeTeste()
    keyring.set_keyring(novo)
    yield novo
    keyring.set_keyring(anterior)


@pytest.fixture
def sem_claude_code(monkeypatch):
    """Os testes nunca abrem o Claude Code real nem leem as conversas do usuário."""
    from app import agentes, plano
    from .falso_sdk import ClienteFalso, servidor_mcp
    ClienteFalso.reiniciar()
    monkeypatch.setattr(plano, "ClaudeSDKClient", ClienteFalso)
    monkeypatch.setattr(agentes, "ClaudeSDKClient", ClienteFalso)
    monkeypatch.setattr(plano, "create_sdk_mcp_server", servidor_mcp)
    monkeypatch.setattr(agentes, "list_sessions", lambda: ClienteFalso.sessoes)
    monkeypatch.setattr(agentes, "fork_session", ClienteFalso.copiar)

    async def consultar(self):
        return ClienteFalso.login
    monkeypatch.setattr(plano.Login, "consultar", consultar)
    return ClienteFalso


async def _subir(app, sock):
    servidor = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    tarefa = asyncio.create_task(servidor.serve(sockets=[sock]))
    while not servidor.started:
        await asyncio.sleep(0.01)
    return servidor, tarefa


def _porta():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    return sock, sock.getsockname()[1]


class Conexao:
    def __init__(self, ws):
        self.ws, self.audio = ws, []

    async def enviar(self, **dados):
        import json
        await self.ws.send(json.dumps(dados))

    async def ate(self, *tipos, prazo=8):
        """Recebe até chegar um dos tipos. Devolve (mensagens JSON, última)."""
        import json
        vistas = []
        async with asyncio.timeout(prazo):
            while True:
                bruto = await self.ws.recv()
                if isinstance(bruto, bytes):
                    self.audio.append((int.from_bytes(bruto[:4], "little"), bruto[4:]))
                    if "audio" in tipos:
                        return vistas, None
                    continue
                vistas.append(json.loads(bruto))
                if vistas[-1]["tipo"] in tipos:
                    return vistas, vistas[-1]


@pytest_asyncio.fixture
async def amb(cofre, request, tmp_path, monkeypatch, sem_claude_code):
    marca = request.node.get_closest_marker("limites")
    falsos = Falsos()
    sf, pf = _porta()
    sa, pa = _porta()
    config = Config(eleven_url=f"http://127.0.0.1:{pf}", claude_url=f"http://127.0.0.1:{pf}", porta=pa, pasta_dados=tmp_path,
                    **(marca.kwargs if marca else {}))
    banco = Banco(":memory:")
    banco.salvar_preferencias({"cerebro": "api"})
    a, b = await asyncio.gather(_subir(falsos.app(), sf), _subir(criar_app(config, banco), sa))
    base = f"http://127.0.0.1:{pa}"

    def conectado():
        cofre.itens.update(ELEVENLABS_API_KEY=CHAVE_BOA, ANTHROPIC_API_KEY=CHAVE_CLAUDE)
        banco.salvar_preferencias({"voice_id": "vozAna", "voz_nome": "Ana", "cerebro": "api"})

    async with httpx.AsyncClient(base_url=base, headers={"origin": base}) as http:
        abertas = []

        async def ao_vivo(origem=base):
            ws = await connect(f"ws://127.0.0.1:{pa}/ao-vivo", origin=origem, max_size=None)
            abertas.append(ws)
            return Conexao(ws)

        yield SimpleNamespace(http=http, falsos=falsos, banco=banco, base=base, ao_vivo=ao_vivo, conectado=conectado, porta=pa)
        await asyncio.gather(*(w.close() for w in abertas))
    for servidor, _ in (a, b):
        servidor.should_exit = True
    await asyncio.gather(a[1], b[1])
