import asyncio
import os
from types import SimpleNamespace

import pytest

from app.agentes import decisao_falada, resumo
from app.plano import isolar_ambiente, montar_pergunta

from .falso_sdk import fim


@pytest.fixture
def plano(amb, sem_claude_code):
    amb.conectado()
    amb.banco.salvar_preferencias({"cerebro": "plano"})
    amb.sdk = sem_claude_code
    return amb


async def ate(condicao, prazo=5):
    async with asyncio.timeout(prazo):
        while not (valor := await condicao()):
            await asyncio.sleep(0.02)
        return valor


async def conversar(c, texto, **extra):
    await c.enviar(tipo="mensagem", texto=texto, origem="voz", falar=False, **extra)
    vistas, _ = await c.ate("fim")
    return vistas, "".join(m["delta"] for m in vistas if m["tipo"] == "texto")


async def novo(amb, nome="Estudos"):
    return (await amb.http.post("/api/agentes", json={"nome": nome, "papel": "Ajuda a estudar C"})).json()


async def ver(amb, aid):
    return (await amb.http.get(f"/api/agentes/{aid}")).json()


# --- respostas pelo plano ---
async def test_responde_pelo_plano_sem_ferramentas_do_computador(plano):
    e = (await plano.http.get("/api/estado")).json()["claude"]
    assert (e["estado"], e["modo"], e["plano"]) == ("conectado", "plano", "pro")
    c = await plano.ao_vivo()
    _, texto = await conversar(c, "Oi")
    assert texto == "Oi, tudo certo por aqui."
    o = plano.sdk.abertos[0].opcoes
    assert o.tools == [] and o.setting_sources == [] and o.strict_mcp_config and o.permission_mode == "dontAsk"
    assert set(o.allowed_tools) >= {"mcp__jarvis__criar_item", "mcp__jarvis__mandar_ordem"}
    assert not plano.falsos.pedidos_claude  # não gasta créditos da API
    await ate(lambda: asyncio.sleep(0, plano.sdk.abertos[0].fechado))
    assert len(plano.sdk.abertos) == 2 and not plano.sdk.abertos[1].fechado  # o próximo já está pronto


async def test_agenda_funciona_pelo_plano(plano):
    plano.sdk.roteiros = [["Certo.", ("criar_item", {"tipo": "tarefa", "titulo": "Comprar pão"}), "Anotado.", fim()]]
    c = await plano.ao_vivo()
    vistas, texto = await conversar(c, "Anota pão")
    assert texto == "Certo. Anotado."
    assert [m["acao"] for m in vistas if m["tipo"] == "acao"] == ["criado"]


@pytest.mark.parametrize("resultado, codigo", [
    (fim("Not logged in · Please run /login", is_error=True), "sem_login"),
    (fim("You've hit your limit", is_error=True, api_error_status=429), "limite_plano"),
    (fim("", is_error=True, stop_reason="refusal"), "recusado"),
    (fim("x", is_error=True, api_error_status=529), "indisponivel"),
])
async def test_erros_do_plano(plano, resultado, codigo):
    plano.sdk.roteiros = [[resultado]]
    vistas, _ = await conversar(await plano.ao_vivo(), "Oi")
    assert [m["codigo"] for m in vistas if m["tipo"] == "erro"] == [codigo]


async def test_interromper_fecha_o_processo(plano):
    plano.sdk.roteiros = [["palavra " * 400, fim()]]
    c = await plano.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    await c.ate("texto")
    await c.enviar(tipo="interromper")
    await ate(lambda: asyncio.sleep(0, plano.sdk.abertos[0].fechado))


def test_pergunta_leva_historico_e_situacao():
    p = montar_pergunta([{"role": "user", "content": "Oi"}, {"role": "assistant", "content": "Olá"},
                         {"role": "user", "content": "E aí?"}], True, "Agora são 10h")
    assert "Usuário: Oi\nJarvis: Olá" in p and "Agora são 10h" in p and p.endswith("E aí?") and "voz alta" in p


def test_ambiente_isolado(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "x")
    isolar_ambiente()
    assert not [n for n in os.environ if n.startswith(("CLAUDE", "ANTHROPIC_"))]


# --- central ---
async def test_importa_conversas_e_trabalha_em_copia(plano, tmp_path):
    plano.sdk.sessoes = [SimpleNamespace(session_id="abc", custom_title="Portfólio", summary="x", cwd=str(tmp_path), last_modified=1000)]
    for _ in range(2):  # sincronizar de novo não duplica
        lista = (await plano.http.get("/api/agentes")).json()["agentes"]
    assert [a["nome"] for a in lista] == ["Portfólio"]
    aid = lista[0]["id"]
    for rodada in range(2):
        plano.sdk.roteiros = [[fim("Feito. RESUMO: Corrigi dois trechos.", "copia-de-abc")]]
        await plano.http.post(f"/api/agentes/{aid}/ordem", json={"ordem": "Revise o README"})
        a = await ate(lambda: _parado(plano, aid))
    assert a["resumo"] == "Corrigi dois trechos."
    assert plano.sdk.copias == [("abc", "Portfólio (Jarvis)")]
    assert {o.opcoes.resume for o in plano.sdk.abertos} == {"copia-de-abc"}
    # a cópia não aparece como outro agente
    plano.sdk.sessoes.append(SimpleNamespace(session_id="copia-de-abc", custom_title="Portfólio (Jarvis)", summary="", cwd="x", last_modified=1))
    assert len((await plano.http.get("/api/agentes")).json()["agentes"]) == 1


async def _parado(amb, aid):
    a = await ver(amb, aid)
    return a if a["estado"] == "parado" and a["terminou_em"] else None


async def test_ordem_por_voz_e_aviso_no_fim(plano):
    a = await novo(plano)
    c = await plano.ao_vivo()
    plano.sdk.roteiros = [[("mandar_ordem", {"agente_id": a["id"], "ordem": "Explique ponteiros"}), "Já passei para ele.", fim()],
                          [fim("Ponteiro guarda um endereço. RESUMO: Expliquei ponteiros.")]]
    vistas, texto = await conversar(c, "Pede pro estudos explicar ponteiros")
    assert texto == "Já passei para ele."
    anuncio = next((m for m in vistas if m["tipo"] == "anuncio"), None) or (await c.ate("anuncio"))[1]
    assert anuncio["mensagem"] == "Estudos terminou. Expliquei ponteiros."
    await c.enviar(tipo="anunciar", id=anuncio["id"], falar=True, conversa_id=vistas[0]["conversa_id"])
    await c.ate("fim")
    assert c.audio  # o aviso é falado
    await conversar(c, "Conta mais", conversa_id=vistas[0]["conversa_id"])
    pergunta = [o.pergunta for o in plano.sdk.abertos if o.pergunta][-1]
    assert "Estudos terminou. Expliquei ponteiros." in pergunta and "Explique ponteiros" in pergunta


async def pedido(amb):
    async def existe():
        return (await amb.http.get("/api/painel")).json()["pedidos"]
    return (await ate(existe))[0]


async def test_acoes_esperam_autorizacao(plano):
    a = await novo(plano)
    plano.sdk.roteiros = [[("Bash", {"command": "del tudo.txt"}), ("Bash", {"command": "dir"}), fim()]]
    await plano.http.post(f"/api/agentes/{a['id']}/ordem", json={"ordem": "Limpe"})
    p = await pedido(plano)
    assert p["detalhe"] == "del tudo.txt" and (await ver(plano, a["id"]))["estado"] == "aguardando"
    assert not p["pode_liberar_edicoes"]
    assert (await plano.http.post(f"/api/pedidos/{p['id']}", json={"permitir": False})).status_code == 204
    assert (await plano.http.post(f"/api/pedidos/{p['id']}", json={"permitir": True})).status_code == 400
    p2 = await pedido(plano)
    await plano.http.post(f"/api/pedidos/{p2['id']}", json={"permitir": True, "liberar_edicoes": True})
    await ate(lambda: _parado(plano, a["id"]))
    cliente = next(o for o in plano.sdk.abertos if o.opcoes.can_use_tool)
    assert [d.behavior for d in cliente.decisoes] == ["deny", "allow"]


async def test_liberar_edicoes_vale_so_para_a_pasta(plano):
    a = await novo(plano)
    plano.sdk.roteiros = [[("Write", {"file_path": "a.txt", "content": "1"}), ("Edit", {"file_path": f"{a['pasta']}/a.txt"}),
                           ("Write", {"file_path": "../fora.txt", "content": "x"}), fim()]]
    await plano.http.post(f"/api/agentes/{a['id']}/ordem", json={"ordem": "Escreva"})
    p = await pedido(plano)
    assert p["pode_liberar_edicoes"]
    await plano.http.post(f"/api/pedidos/{p['id']}", json={"permitir": True, "liberar_edicoes": True})
    p2 = await ate(lambda: _outro(plano, p["id"]))
    assert "fora.txt" in p2["detalhe"] and not p2["pode_liberar_edicoes"]
    await plano.http.post(f"/api/agentes/{a['id']}/parar")
    assert (await ver(plano, a["id"]))["estado"] == "parado"
    assert (await plano.http.get("/api/painel")).json()["pedidos"] == []


async def _outro(amb, anterior):
    p = (await amb.http.get("/api/painel")).json()["pedidos"]
    return p[0] if p and p[0]["id"] != anterior else None


async def test_autorizar_falando(plano, monkeypatch):
    a = await novo(plano)
    plano.sdk.roteiros = [[("Bash", {"command": "dir"}), fim()]]
    c = await plano.ao_vivo()
    await plano.http.post(f"/api/agentes/{a['id']}/ordem", json={"ordem": "Liste"})
    await pedido(plano)
    perguntas = len([o for o in plano.sdk.abertos if o.pergunta])
    assert "acabou de chegar" in (await conversar(c, "Autorizo."))[1]
    await asyncio.sleep(1.6)
    assert (await conversar(c, "Autorizo."))[1] == "Autorizado. Estudos vai continuar."
    await ate(lambda: _parado(plano, a["id"]))
    assert len([o for o in plano.sdk.abertos if o.pergunta]) == perguntas  # o modelo não participa da decisão


@pytest.mark.parametrize("texto, decisao", [
    ("Autorizo.", True), ("Jarvis, autorizo", True), ("Pode, eu autorizo!", True), ("Não autorizo.", False), ("Nego", False),
    ("Sim", None), ("Pode", None), ("Autorizo se ele não apagar nada", None), ("Não sei se autorizo", None), ("Oi", None),
])
def test_so_frases_claras_decidem(texto, decisao):
    assert decisao_falada(texto) is decisao


async def test_limites_da_central(plano):
    ids = [(await novo(plano, n))["id"] for n in "abc"]
    plano.sdk.roteiros = [[("Bash", {"command": "x"}), fim()] for _ in ids]
    r = [await plano.http.post(f"/api/agentes/{i}/ordem", json={"ordem": "x"}) for i in (ids[0], ids[0], ids[1], ids[2])]
    assert [x.status_code for x in r] == [200, 400, 200, 400]
    assert (await plano.http.delete(f"/api/agentes/{ids[0]}")).status_code == 400
    assert (await plano.http.delete(f"/api/agentes/{ids[2]}")).status_code == 204
    assert (await plano.http.post("/api/agentes", json={"nome": "x", "papel": ""})).status_code == 400
    assert (await plano.http.post("/api/agentes/999/ordem", json={"ordem": "x"})).status_code == 400


def test_resumo_para_falar():
    assert resumo("Longo...\n\n**RESUMO:** Fiz `isso` e *aquilo*.") == "Fiz isso e aquilo."
    assert len(resumo("palavra " * 200)) <= 281
