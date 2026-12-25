import pytest

from app.conversa import montar_contexto
from app.eleven import Fala, classificar
from app.frases import Segmentador


def falar(texto, tamanho=3):
    s, frases = Segmentador(), []
    for i in range(0, len(texto), tamanho):
        frases += s.adicionar(texto[i:i + tamanho])
    return frases + ([f] if (f := s.final()) else [])


@pytest.mark.parametrize("texto, esperado", [
    ("Olá, tudo bem com você hoje? Que bom te ver.", ["Olá, tudo bem com você hoje?", "Que bom te ver."]),
    ("Custa 3.500 reais e meio por mês. Certo?", ["Custa 3.500 reais e meio por mês.", "Certo?"]),
    ("Procure hoje mesmo o Dr. Silva no centro. Ele ajuda.", ["Procure hoje mesmo o Dr. Silva no centro.", "Ele ajuda."]),
    ("**Atenção** ao `código` que veio ontem.", ["Atenção ao código que veio ontem."]),
    ("...", []),
])
def test_segmentador(texto, esperado):
    assert falar(texto) == esperado


def test_segmentador_nao_perde_texto_longo_sem_pontuacao():
    texto = "palavra " * 90
    frases = falar(texto)
    assert " ".join(frases) == texto.strip()
    assert max(map(len, frases)) <= 220


def msg(papel, texto, ouvido=None, interrompida=0):
    return {"papel": papel, "texto": texto, "ouvido": ouvido, "interrompida": interrompida}


def test_contexto_usa_so_o_que_foi_ouvido():
    assert montar_contexto([
        msg("user", "Conte uma história"), msg("assistant", "Era uma vez um rei muito velho.", "Era uma vez", 1),
        msg("user", "Outra"),
    ]) == [{"role": "user", "content": "Conte uma história"}, {"role": "assistant", "content": "Era uma vez…"},
           {"role": "user", "content": "Outra"}]


def test_contexto_junta_falas_quando_nada_foi_ouvido():
    assert montar_contexto([msg("user", "Eu queria"), msg("assistant", "Sim?", "", 1), msg("user", "saber as horas")]) == [
        {"role": "user", "content": "Eu queria\nsaber as horas"}]


def test_contexto_cortado_comeca_pelo_usuario():
    historico = [msg("user" if i % 2 == 0 else "assistant", str(i)) for i in range(61)]
    contexto = montar_contexto(historico)
    assert contexto[0]["role"] == "user" and contexto[-1]["content"] == "60"


def test_texto_ouvido_corta_em_palavra_inteira():
    f = Fala(None)
    f._alinhar({"chars": list("Olá mundo grande"), "charStartTimesMs": [i * 100 for i in range(16)]})
    assert f.ouvido_ate(0) == ""
    assert f.ouvido_ate(650) == "Olá"
    assert f.ouvido_ate(9999) == "Olá mundo grande"
    assert not f.ouvida_inteira(650) and f.ouvida_inteira(9999)


@pytest.mark.parametrize("status, motivo, codigo", [
    (401, "invalid_api_key unauthorized", "chave_invalida"),
    (401, "missing_permissions", "sem_permissao"),
    (401, "quota_exceeded", "sem_creditos"),
    (402, "payment_required", "sem_creditos"),
    (429, "too_many_concurrent_requests", "muitas_requisicoes"),
    (404, "voice_not_found", "voz_inexistente"),
    (503, "", "indisponivel"),
])
def test_classificacao_de_erros(status, motivo, codigo):
    assert classificar(status, motivo).codigo == codigo
