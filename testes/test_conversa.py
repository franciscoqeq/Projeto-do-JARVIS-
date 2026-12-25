import asyncio

import pytest

from app.eleven import BYTES_POR_MS

from .falsos import MS_POR_LETRA


async def test_texto_sem_fala(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="texto", falar=False)
    vistas, _ = await c.ate("fim")
    assert "".join(m["delta"] for m in vistas if m["tipo"] == "texto") == amb.falsos.resposta
    assert not c.audio and not amb.falsos.falas
    pedido = amb.falsos.pedidos_claude[0]
    assert pedido["model"] == "claude-haiku-5-5" and pedido["output_config"] == {"effort": "low"}
    assert "fallbacks" not in pedido and pedido["stream"] is True


@pytest.mark.limites(claude_modelo="claude-opus-5-6")
async def test_opus_tem_modelo_reserva(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    await c.ate("fim")
    pedido = amb.falsos.pedidos_claude[0]
    assert pedido["model"] == "claude-opus-5-6" and pedido["fallbacks"] == "default"


async def test_resposta_falada_em_portugues_com_a_voz_escolhida(amb):
    amb.conectado()
    amb.banco.salvar_preferencias({"velocidade": 0.9})
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    _, fim = await c.ate("fim")
    fala = amb.falsos.falas[0]
    assert fala["voz"] == "vozAna"
    assert fala["query"]["language_code"] == "pt" and fala["query"]["output_format"] == "pcm_24000"
    assert fala["mensagens"][0]["voice_settings"]["speed"] == 0.9
    textos = [m["text"] for m in fala["mensagens"]]
    assert "".join(textos).strip() == amb.falsos.resposta and textos[-1] == ""
    assert len(textos) > 3  # frases separadas, não tudo no fim
    assert c.audio and all(rid == fim["resposta_id"] for rid, _ in c.audio)
    assert sum(len(p) for _, p in c.audio) / BYTES_POR_MS == pytest.approx(len("".join(textos[1:])) * MS_POR_LETRA)
    assert amb.banco.uso_hoje()["caracteres"] == pytest.approx(len(amb.falsos.resposta), abs=3)


async def test_audio_comeca_antes_do_texto_acabar(amb):
    amb.conectado()
    amb.falsos.atraso = 0.05
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    vistas, _ = await c.ate("audio")
    assert len("".join(m.get("delta", "") for m in vistas)) < len(amb.falsos.resposta)


async def test_interrupcao_durante_a_geracao(amb):
    amb.conectado()
    amb.falsos.atraso = 0.05
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    vistas, _ = await c.ate("audio")
    cid = vistas[0]["conversa_id"]
    await c.enviar(tipo="interromper", ms_ouvidos=9.5 * MS_POR_LETRA)
    _, fim = await c.ate("fim")
    assert fim["interrompida"]
    m = amb.banco.mensagens(cid)[1]
    assert m["interrompida"] and m["ouvido"] == "Olá, tudo" and len(m["texto"]) < len(amb.falsos.resposta)
    await asyncio.sleep(0.1)
    assert amb.falsos.falas[0]["fechada"]
    antes = len(c.audio)
    await c.enviar(tipo="mensagem", texto="Continue", origem="voz", falar=False, conversa_id=cid)
    await c.ate("fim")
    assert len(c.audio) == antes
    assert amb.falsos.pedidos_claude[1]["messages"] == [
        {"role": "user", "content": "Oi"}, {"role": "assistant", "content": "Olá, tudo…"},
        {"role": "user", "content": "Continue"}]


async def test_interrupcao_enquanto_ainda_toca(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    vistas, _ = await c.ate("fim")
    cid = vistas[0]["conversa_id"]
    await c.enviar(tipo="mensagem", texto="Espera", origem="voz", falar=False, conversa_id=cid, ms_ouvidos=4 * MS_POR_LETRA)
    await c.ate("fim")
    assert amb.banco.mensagens(cid)[1]["interrompida"] == 1


async def test_fala_ouvida_ate_o_fim_nao_conta_como_interrompida(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    vistas, _ = await c.ate("fim")
    cid = vistas[0]["conversa_id"]
    total = sum(len(p) for _, p in c.audio) / BYTES_POR_MS
    await c.enviar(tipo="mensagem", texto="Legal", origem="voz", falar=False, conversa_id=cid, ms_ouvidos=total)
    await c.ate("fim")
    assert amb.banco.mensagens(cid)[1]["interrompida"] == 0


@pytest.mark.parametrize("motivo, codigo", [("quota_exceeded", "sem_creditos"), ("invalid_api_key", "chave_invalida")])
async def test_voz_falha_mas_texto_continua(amb, motivo, codigo):
    amb.conectado()
    amb.falsos.erro_fala = motivo
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", origem="voz", falar=True)
    vistas, fim = await c.ate("fim")
    assert [m["codigo"] for m in vistas if m["tipo"] == "aviso"] == [codigo]
    assert "".join(m["delta"] for m in vistas if m["tipo"] == "texto") == amb.falsos.resposta
    assert not fim["interrompida"]


async def test_sem_chave_do_claude_da_erro_claro(amb):
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    vistas, _ = await c.ate("fim")
    assert [m["codigo"] for m in vistas if m["tipo"] == "erro"] == ["nao_configurado"]


async def test_sem_creditos_aparece_no_estado(amb):
    async def claude():
        return (await amb.http.get("/api/estado")).json()["claude"]["estado"]
    amb.conectado()
    amb.falsos.sem_creditos = True
    assert await claude() == "sem_creditos"
    amb.falsos.sem_creditos = False
    assert [await claude(), await claude()] == ["conectado", "conectado"]
    assert amb.falsos.verificacoes == 1  # não gasta de novo a cada consulta
    # os créditos acabam no meio do uso
    amb.falsos.sem_creditos = True
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    vistas, _ = await c.ate("fim")
    assert [m["codigo"] for m in vistas if m["tipo"] == "erro"] == ["sem_creditos"]
    assert await claude() == "sem_creditos"


async def test_recusa_do_modelo(amb):
    amb.conectado()
    amb.falsos.recusar = True
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    vistas, _ = await c.ate("fim")
    assert [m["codigo"] for m in vistas if m["tipo"] == "erro"] == ["recusado"]


async def test_microfone_exige_consentimento(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="iniciar_voz")
    _, m = await c.ate("erro_voz")
    assert m["codigo"] == "sem_consentimento" and not amb.falsos.tokens
    await amb.http.post("/api/consentimento")
    await c.enviar(tipo="iniciar_voz")
    _, m = await c.ate("voz_pronta")
    assert "token=sutkn_1" in m["url"] and "turn_prediction" in m["url"] and "language_code=pt" in m["url"]
    assert "chave-de-teste" not in m["url"]
    assert amb.falsos.tokens == [900]
    await asyncio.sleep(0.2)
    await c.enviar(tipo="encerrar_voz")
    await asyncio.sleep(0.1)
    assert 0.1 < amb.banco.uso_hoje()["segundos_mic"] < 2


@pytest.mark.limites(limite_segundos_mic_dia=60)
async def test_limite_diario_do_microfone(amb):
    amb.conectado()
    await amb.http.post("/api/consentimento")
    c = await amb.ao_vivo()
    await c.enviar(tipo="iniciar_voz")
    await c.ate("voz_pronta")
    assert amb.falsos.tokens == [60]
    amb.banco.somar_uso(segundos_mic=55)
    await c.enviar(tipo="iniciar_voz")
    assert (await c.ate("erro_voz"))[1]["codigo"] == "limite_microfone"


@pytest.mark.limites(limite_caracteres_dia=40)
async def test_limite_diario_de_fala(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=True)
    vistas, _ = await c.ate("fim")
    assert [m["codigo"] for m in vistas if m["tipo"] == "aviso"] == ["limite_fala"]
    assert "".join(m["delta"] for m in vistas if m["tipo"] == "texto") == amb.falsos.resposta
    assert amb.banco.uso_hoje()["caracteres"] <= 40


@pytest.mark.limites(limite_mensagens_minuto=2, tamanho_max_mensagem=10)
async def test_limites_de_mensagem(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="x" * 11)
    assert (await c.ate("erro"))[1]["codigo"] == "mensagem_longa"
    for _ in range(2):
        await c.enviar(tipo="mensagem", texto="Oi")
        await c.ate("fim")
    await c.enviar(tipo="mensagem", texto="Oi")
    assert (await c.ate("erro"))[1]["codigo"] == "limite_mensagens"


async def test_navegador_fecha_no_meio(amb):
    amb.conectado()
    amb.falsos.atraso = 0.05
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=True)
    vistas, _ = await c.ate("audio")
    await c.ws.close()
    await asyncio.sleep(0.4)
    m = amb.banco.mensagens(vistas[0]["conversa_id"])
    assert len(m) == 2 and m[1]["interrompida"]
    assert amb.falsos.falas[0]["fechada"]


async def test_historico(amb):
    amb.conectado()
    c = await amb.ao_vivo()
    await c.enviar(tipo="mensagem", texto="Oi", falar=False)
    vistas, _ = await c.ate("fim")
    cid = vistas[0]["conversa_id"]
    assert (await amb.http.get("/api/conversas")).json()["conversas"][0]["titulo"] == "Oi"
    assert len((await amb.http.get(f"/api/conversas/{cid}")).json()["mensagens"]) == 2
    assert (await amb.http.delete(f"/api/conversas/{cid}")).status_code == 204
    assert amb.banco.mensagens(cid) == []
