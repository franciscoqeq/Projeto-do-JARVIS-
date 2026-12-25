import json

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .falsos import CHAVE_BOA, CHAVE_CLAUDE, CHAVE_SEM_PERMISSAO


async def test_sem_chaves_nao_finge_conexao(amb):
    e = (await amb.http.get("/api/estado")).json()
    assert e["elevenlabs"]["estado"] == "nao_configurado"
    assert e["claude"]["estado"] == "nao_configurado"
    assert (await amb.http.get("/api/vozes")).json()["codigo"] == "nao_configurado"


async def test_chave_recusada_nao_e_guardada(amb, cofre):
    r = await amb.http.put("/api/chaves/elevenlabs", json={"chave": "chave-errada-123"})
    assert (r.status_code, r.json()["codigo"]) == (400, "chave_invalida")
    r = await amb.http.put("/api/chaves/claude", json={"chave": "chave-errada-123"})
    assert (r.status_code, r.json()["codigo"]) == (400, "chave_invalida")
    assert cofre.itens == {}


async def test_chave_aceita_vai_para_o_cofre_e_nunca_volta(amb, cofre):
    corpos = [(await amb.http.put("/api/chaves/elevenlabs", json={"chave": CHAVE_BOA})).text,
              (await amb.http.put("/api/chaves/claude", json={"chave": CHAVE_CLAUDE})).text]
    corpos += [(await amb.http.get(f"/api/{c}")).text for c in ("estado", "preferencias", "vozes", "conversas")]
    e = json.loads(corpos[2])
    assert e["elevenlabs"]["estado"] == e["claude"]["estado"] == "conectado"
    assert e["elevenlabs"]["plano"] == "starter" and e["elevenlabs"]["final"] == "1234"
    assert cofre.itens == {"ELEVENLABS_API_KEY": CHAVE_BOA, "ANTHROPIC_API_KEY": CHAVE_CLAUDE}
    assert not any(chave in corpo for corpo in corpos for chave in (CHAVE_BOA, CHAVE_CLAUDE))
    await amb.http.delete("/api/chaves/elevenlabs")
    assert "ELEVENLABS_API_KEY" not in cofre.itens


async def test_chave_sem_creditos_e_guardada_com_aviso(amb, cofre):
    amb.falsos.sem_creditos = True
    r = await amb.http.put("/api/chaves/claude", json={"chave": CHAVE_CLAUDE})
    assert r.status_code == 200 and r.json()["claude"]["estado"] == "sem_creditos"
    assert cofre.itens["ANTHROPIC_API_KEY"] == CHAVE_CLAUDE


async def test_chave_restrita_conecta_sem_mostrar_plano(amb):
    r = (await amb.http.put("/api/chaves/elevenlabs", json={"chave": CHAVE_SEM_PERMISSAO})).json()
    assert r["elevenlabs"]["estado"] == "conectado" and "plano" not in r["elevenlabs"]


async def test_variavel_de_ambiente_tem_prioridade(amb, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", CHAVE_BOA)
    assert (await amb.http.get("/api/estado")).json()["elevenlabs"]["origem"] == "ambiente"
    assert (await amb.http.put("/api/chaves/elevenlabs", json={"chave": CHAVE_BOA})).status_code == 409


async def test_vozes_em_portugues_primeiro(amb):
    amb.conectado()
    v = (await amb.http.get("/api/vozes")).json()["vozes"]
    assert [x["nome"] for x in v] == ["Ana", "Clone", "John"]
    assert [x["clonada"] for x in v] == [False, True, False]


async def test_voz_clonada_exige_autorizacao(amb):
    amb.conectado()
    r = await amb.http.put("/api/preferencias", json={"voice_id": "vozClone"})
    assert (r.status_code, r.json()["codigo"]) == (409, "confirmar_autorizacao")
    assert amb.banco.preferencias()["voice_id"] == "vozAna"
    r = await amb.http.post("/api/voz/testar", json={"voice_id": "vozClone"})
    assert r.status_code == 409
    r = await amb.http.put("/api/preferencias", json={"voice_id": "vozClone", "autorizacao": True})
    assert r.json()["voice_id"] == "vozClone"


async def test_voz_de_outra_conta_e_recusada(amb):
    amb.conectado()
    r = await amb.http.put("/api/preferencias", json={"voice_id": "naoexiste"})
    assert r.json()["codigo"] == "voz_inexistente"


@pytest.mark.parametrize("corpo", [{"velocidade": 2}, {"velocidade": "1"}, {"estilo": -1}, {"modelo": "x"}, {"resposta_falada": 1}])
async def test_ajustes_invalidos(amb, corpo):
    assert (await amb.http.put("/api/preferencias", json=corpo)).status_code == 400


async def test_testar_voz_usa_os_ajustes_salvos(amb):
    amb.conectado()
    await amb.http.put("/api/preferencias", json={"velocidade": 1.15, "estilo": 0.4})
    r = await amb.http.post("/api/voz/testar", json={})
    assert r.headers["content-type"] == "audio/mpeg" and r.content
    pedido = amb.falsos.falas[0]
    assert pedido["voz"] == "vozAna" and pedido["amostra"]["language_code"] == "pt"
    assert pedido["amostra"]["voice_settings"]["speed"] == 1.15 and pedido["amostra"]["voice_settings"]["style"] == 0.4
    assert amb.banco.uso_hoje()["caracteres"] > 0


async def test_outro_site_nao_consegue_usar_o_servidor(amb):
    mal = {"origin": "https://site-malicioso.example"}
    assert (await amb.http.get("/api/conversas", headers=mal)).status_code == 403
    assert (await amb.http.put("/api/preferencias", json={}, headers=mal)).status_code == 403
    assert (await amb.http.get("/api/conversas", headers={"host": f"rebind.example:{amb.porta}"})).status_code == 403
    assert (await amb.http.post("/api/consentimento", headers={"origin": ""})).status_code == 403
    r = await amb.http.put("/api/preferencias", content="{}", headers={"content-type": "text/plain"})
    assert r.status_code == 415
    with pytest.raises((InvalidStatus, ConnectionClosed)):
        await (await amb.ao_vivo("https://site-malicioso.example")).ate("x")


async def test_painel_mostra_dados_reais(amb):
    p = (await amb.http.get("/api/painel")).json()
    assert p["memoria"] == {"conversas": 0, "mensagens": 0, "hoje": 0, "pontos": []}
    assert all(0 <= p["maquina"][k] <= 100 for k in ("cpu", "ram", "disco")) and p["maquina"]["ram"] > 0
    cid = amb.banco.criar_conversa("Oi")["id"]
    amb.banco.adicionar_mensagem(cid, "user", "Oi", "texto")
    amb.banco.adicionar_mensagem(cid, "assistant", "Olá!", "texto")
    amb.banco._executar("UPDATE mensagens SET criada_em = 0 WHERE papel = 'user'")
    m = (await amb.http.get("/api/painel")).json()["memoria"]
    assert (m["conversas"], m["mensagens"], m["hoje"]) == (1, 2, 1)
    assert [(x["papel"], x["tamanho"]) for x in m["pontos"]] == [("user", 2), ("assistant", 4)]


async def test_cabecalhos_de_seguranca(amb):
    r = await amb.http.get("/")
    assert r.status_code == 200 and "default-src 'none'" in r.headers["content-security-policy"]
    assert (await amb.http.get("/../app/segredos.py")).status_code == 404
