from datetime import datetime, timedelta

import pytest

from app import agenda as mod
from app.agenda import Agenda, ErroAgenda, situacao
from app.banco import Banco

AGORA = "2026-12-25T10:00"


@pytest.fixture
def agenda(monkeypatch):
    monkeypatch.setattr(mod, "agora_texto", lambda: AGORA)
    return Agenda(Banco(":memory:"))


def evento(agenda, quando="2026-12-25T15:00", **extra):
    return agenda.criar({"tipo": "evento", "titulo": "Reunião", "quando": quando, **extra})


@pytest.mark.parametrize("quando, lembrete", [
    ("2026-12-25T15:00", "2026-12-25T14:50"),   # dez minutos antes
    ("2026-12-25T10:05", "2026-12-25T10:05"),   # perto demais: na hora
    ("2026-12-24T15:00", None),                 # já passou
    ("2026-12-26", None),                       # dia inteiro
])
def test_lembrete_padrao(agenda, quando, lembrete):
    assert evento(agenda, quando)["lembrar_em"] == lembrete


def test_null_dispensa_o_lembrete(agenda):
    assert evento(agenda, lembrar_em=None)["lembrar_em"] is None


@pytest.mark.parametrize("dados, trecho", [
    ({"tipo": "evento", "titulo": "X"}, "data"),
    ({"tipo": "tarefa", "titulo": "  "}, "título"),
    ({"tipo": "outro", "titulo": "X"}, "tipo"),
    ({"tipo": "tarefa", "titulo": "X", "quando": "amanhã"}, "formato"),
    ({"tipo": "tarefa", "titulo": "X", "quando": "2026-02-30"}, "formato"),
    ({"tipo": "tarefa", "titulo": "X", "lembrar_em": "2026-12-26"}, "formato"),
    ({"tipo": "tarefa", "titulo": "X", "lembrar_em": "2026-12-25T09:00"}, "passado"),
    ({"tipo": "evento", "titulo": "X", "quando": "2026-12-25T15:00", "fim": "2026-12-25T14:00"}, "depois"),
])
def test_entradas_invalidas(agenda, dados, trecho):
    with pytest.raises(ErroAgenda, match=trecho):
        agenda.criar(dados)


def test_lembrete_e_termino_acompanham_a_mudanca(agenda):
    e = evento(agenda, fim="2026-12-25T16:00", lembrar_em="2026-12-25T14:30")
    e = agenda.alterar(e["id"], {"quando": "2026-12-28T09:00"})
    assert (e["fim"], e["lembrar_em"]) == ("2026-12-28T10:00", "2026-12-28T08:30")
    e = agenda.alterar(e["id"], {"quando": "2026-12-29"})
    assert (e["fim"], e["lembrar_em"]) == (None, None)
    t = agenda.criar({"tipo": "tarefa", "titulo": "Conta", "quando": "2026-12-26", "lembrar_em": "2026-12-26T09:00"})
    assert agenda.alterar(t["id"], {"quando": "2026-12-28"})["lembrar_em"] == "2026-12-28T09:00"
    assert agenda.alterar(t["id"], {"quando": None})["lembrar_em"] is None


def test_quem_dispensou_o_lembrete_continua_sem_ele(agenda):
    e = evento(agenda, lembrar_em=None)
    assert agenda.alterar(e["id"], {"quando": "2026-12-26T15:00"})["lembrar_em"] is None


def test_ciclo_do_lembrete(agenda, monkeypatch):
    e = evento(agenda)
    assert agenda.lembretes() == []
    monkeypatch.setattr(mod, "agora_texto", lambda: "2026-12-25T14:50")
    assert [i["id"] for i in agenda.lembretes()] == [e["id"]]
    agenda.dispensar_lembrete(e["id"], 5)
    assert agenda.lembretes() == []
    monkeypatch.setattr(mod, "agora_texto", lambda: "2026-12-25T14:55")
    assert len(agenda.lembretes()) == 1
    agenda.dispensar_lembrete(e["id"])
    assert agenda.lembretes() == []
    # depois de avisado, ainda dá para editar; e uma hora nova volta a avisar
    assert agenda.alterar(e["id"], {"titulo": "Outra"})["titulo"] == "Outra"
    assert agenda.alterar(e["id"], {"quando": "2026-12-25T18:00"})["avisado"] == 0


def test_concluir_enquanto_o_lembrete_toca(agenda, monkeypatch):
    t = agenda.criar({"tipo": "tarefa", "titulo": "Remédio", "lembrar_em": "2026-12-25T10:30"})
    monkeypatch.setattr(mod, "agora_texto", lambda: "2026-12-25T10:40")
    assert agenda.alterar(t["id"], {"concluido": True})["concluido_em"]
    assert agenda.lembretes() == []


def test_concluir_apagar_e_restaurar(agenda):
    t = agenda.criar({"tipo": "tarefa", "titulo": "Pão", "lembrar_em": "2026-12-25T10:00"})
    assert len(agenda.lembretes()) == 1
    agenda.alterar(t["id"], {"concluido": True})
    assert agenda.lembretes() == [] and agenda.listar() == [] and len(agenda.listar(concluidos=True)) == 1
    assert agenda.da_tela()["tarefas"][0]["concluido_em"] == AGORA
    agenda.alterar(t["id"], {"concluido": False})
    agenda.apagar(t["id"])
    assert agenda.listar(concluidos=True) == []
    agenda.restaurar(t["id"])
    assert len(agenda.listar()) == 1
    with pytest.raises(ErroAgenda):
        agenda.apagar(999)


def test_listar_por_periodo(agenda):
    for quando in ("2026-12-24T10:00", "2026-12-26", "2026-12-26T23:00", "2026-12-27T08:00"):
        evento(agenda, quando)
    assert [i["quando"] for i in agenda.listar("2026-12-26", "2026-12-26")] == ["2026-12-26", "2026-12-26T23:00"]
    assert [i["quando"] for i in agenda.da_tela()["eventos"]] == ["2026-12-26", "2026-12-26T23:00", "2026-12-27T08:00"]


# --- pela conversa ---
def daqui(**k):
    return (datetime.now() + timedelta(**k)).strftime("%Y-%m-%dT%H:%M")


async def test_criar_por_voz(amb):
    amb.conectado()
    quando = daqui(days=1)
    amb.falsos.roteiro = [["Certo.", ("criar_item", {"tipo": "evento", "titulo": "Reunião com a Paula", "quando": quando})],
                          ["Marquei a reunião para amanhã."]]
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Marca reunião com a Paula amanhã", origem="voz", falar=True)
    vistas, _ = await c.ate("fim")
    acao = next(m for m in vistas if m["tipo"] == "acao")
    assert acao["acao"] == "criado" and acao["item"]["quando"] == quando
    texto = "".join(m["delta"] for m in vistas if m["tipo"] == "texto")
    assert texto == "Certo. Marquei a reunião para amanhã."
    assert "".join(m["text"] for m in amb.falsos.falas[0]["mensagens"]).split() == texto.split()
    p1, p2 = amb.falsos.pedidos_claude
    assert {t["name"] for t in p1["tools"]} >= {"criar_item", "alterar_item", "apagar_item"}
    assert p1["system"] == p2["system"] and "Próximos dias" in p1["system"]
    assert p2["messages"][-2]["content"][-1]["type"] == "tool_use"
    resultado = p2["messages"][-1]["content"][0]
    assert resultado["tool_use_id"] == p2["messages"][-2]["content"][-1]["id"] and not resultado["is_error"]
    assert len((await amb.http.get("/api/itens")).json()["eventos"]) == 1
    # na próxima mensagem o item já aparece nas instruções
    await c.enviar(tipo="mensagem", texto="O que tenho amanhã?", falar=False)
    await c.ate("fim")
    assert "Reunião com a Paula" in amb.falsos.pedidos_claude[-1]["system"]


async def test_erro_da_ferramenta_volta_para_o_claude(amb):
    amb.conectado()
    amb.falsos.roteiro = [[("alterar_item", {"id": 42, "concluido": True})], ["Não achei essa tarefa."]]
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Conclui a 42", falar=False)
    vistas, _ = await c.ate("fim")
    assert not [m for m in vistas if m["tipo"] in ("acao", "erro")]
    r = amb.falsos.pedidos_claude[1]["messages"][-1]["content"][0]
    assert r["is_error"] and "42" in r["content"]


async def test_concluir_por_voz_e_varias_ferramentas_juntas(amb):
    amb.conectado()
    ids = [(await amb.http.post("/api/itens", json={"tipo": "tarefa", "titulo": t})).json()["id"] for t in "ab"]
    amb.falsos.roteiro = [[("alterar_item", {"id": ids[0], "concluido": True}), ("apagar_item", {"id": ids[1]})], ["Feito."]]
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Terminei a, apaga b", falar=False)
    vistas, _ = await c.ate("fim")
    assert [m["acao"] for m in vistas if m["tipo"] == "acao"] == ["concluido", "apagado"]
    assert len(amb.falsos.pedidos_claude[1]["messages"][-1]["content"]) == 2


async def test_ferramentas_em_circulo_param(amb):
    amb.conectado()
    amb.falsos.roteiro = [[("listar_itens", {})] for _ in range(20)]
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    await c.ate("fim")
    assert len(amb.falsos.pedidos_claude) == 8


async def test_rotas_da_agenda(amb):
    r = await amb.http.post("/api/itens", json={"tipo": "tarefa", "titulo": "Pagar luz", "lembrar_em": daqui()})
    i = r.json()["id"]
    assert r.status_code == 201
    assert [x["id"] for x in (await amb.http.get("/api/painel")).json()["lembretes"]] == [i]
    assert (await amb.http.post(f"/api/itens/{i}/lembrete", json={"adiar_minutos": 0})).status_code == 400
    await amb.http.post(f"/api/itens/{i}/lembrete", json={})
    assert (await amb.http.get("/api/painel")).json()["lembretes"] == []
    assert (await amb.http.patch(f"/api/itens/{i}", json={"concluido": True})).json()["concluido_em"]
    assert (await amb.http.delete(f"/api/itens/{i}")).json()["apagado_em"]
    assert not (await amb.http.post(f"/api/itens/{i}/restaurar")).json()["apagado_em"]
    r = await amb.http.post("/api/itens", json={"tipo": "evento", "titulo": "X"})
    assert (r.status_code, r.json()["codigo"]) == (400, "agenda")


def test_situacao_traz_data_e_itens(agenda):
    agenda.criar({"tipo": "tarefa", "titulo": "Comprar pão"})
    texto = situacao(agenda)
    assert f"{datetime.now():%Y-%m-%d}" in texto and "Comprar pão" in texto
