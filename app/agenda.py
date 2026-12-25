"""Tarefas, compromissos e lembretes.

Datas são textos no horário deste computador: "2026-12-25" (dia inteiro) ou
"2026-12-25T15:00". Assim podem ser comparadas e ordenadas como estão.
"""
import json
from datetime import datetime, timedelta

from .banco import Banco

TIPOS = ("tarefa", "evento")
CAMPOS = ("titulo", "quando", "fim", "nota", "lembrar_em")
MAX_LISTA = 100


class ErroAgenda(Exception):
    """A mensagem serve tanto para a tela quanto para o Claude corrigir o pedido."""


def agora_texto() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


def _data(campo: str, valor, com_hora: bool = False) -> str | None:
    if valor in (None, ""):
        return None
    for formato in ("%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            texto = datetime.strptime(str(valor), formato).strftime(formato)
        except ValueError:
            continue
        if com_hora and "T" not in texto:
            break
        return texto
    esperado = "AAAA-MM-DDTHH:MM" if com_hora else "AAAA-MM-DD ou AAAA-MM-DDTHH:MM"
    raise ErroAgenda(f"{campo} precisa estar no formato {esperado}.")


def _texto(campo: str, valor, limite: int) -> str:
    texto = " ".join(str(valor or "").split())
    if len(texto) > limite:
        raise ErroAgenda(f"{campo} passa de {limite} caracteres.")
    return texto


def _somar(quando: str, quanto: timedelta) -> str:
    return (datetime.fromisoformat(quando) + quanto).strftime("%Y-%m-%dT%H:%M")


def _lembrete_padrao(quando: str | None) -> str | None:
    """Dez minutos antes; se já for tarde para isso, na hora. Nada para o que passou ou não tem hora."""
    if "T" not in (quando or "") or quando < agora_texto():
        return None
    antes = _somar(quando, timedelta(minutes=-10))
    return antes if antes > agora_texto() else quando


class Agenda:
    def __init__(self, banco: Banco):
        self._banco = banco

    def obter(self, item_id) -> dict:
        achados = self._banco._linhas(
            "SELECT * FROM itens WHERE id = ?", item_id) if isinstance(item_id, int) else []
        if not achados:
            raise ErroAgenda(f"Não existe item com id {item_id}.")
        return achados[0]

    def _conferir(self, item: dict, lembrete_novo: bool) -> None:
        if not item["titulo"]:
            raise ErroAgenda("O título não pode ficar vazio.")
        if lembrete_novo and item["lembrar_em"] and item["lembrar_em"] < agora_texto():
            raise ErroAgenda(f"O lembrete ficaria no passado ({item['lembrar_em']}). Agora são {agora_texto()}.")
        if item["tipo"] == "evento" and not item["quando"]:
            raise ErroAgenda("Um evento precisa de data em 'quando'.")
        if item["fim"]:
            if not item["quando"] or "T" not in item["quando"]:
                raise ErroAgenda("'fim' só vale para itens com hora de início.")
            if item["fim"] <= item["quando"]:
                raise ErroAgenda("'fim' precisa ser depois do início.")

    def _limpar(self, dados: dict) -> dict:
        limpos = {}
        for campo in CAMPOS:
            if campo not in dados:
                continue
            valor = dados[campo]
            limpos[campo] = (_texto("O título", valor, 200) if campo == "titulo"
                             else _texto("A nota", valor, 1000) if campo == "nota"
                             else _data(campo, valor, com_hora=campo != "quando"))
        return limpos

    def criar(self, dados: dict) -> dict:
        if dados.get("tipo") not in TIPOS:
            raise ErroAgenda("tipo precisa ser 'tarefa' ou 'evento'.")
        item = {"tipo": dados["tipo"], "titulo": "", "quando": None, "fim": None, "nota": "",
                "lembrar_em": None, **self._limpar(dados)}
        self._conferir(item, lembrete_novo=True)
        if "lembrar_em" not in dados and item["tipo"] == "evento":
            item["lembrar_em"] = _lembrete_padrao(item["quando"])
        cur = self._banco._executar(
            "INSERT INTO itens (tipo, titulo, quando, fim, nota, lembrar_em, criado_em) "
            "VALUES (:tipo, :titulo, :quando, :fim, :nota, :lembrar_em, :criado_em)",
            nomeados={**item, "criado_em": agora_texto()})
        return self.obter(cur.lastrowid)

    def alterar(self, item_id: int, dados: dict) -> dict:
        atual = self.obter(item_id)
        novos = self._limpar(dados)
        item = {**atual, **novos}
        if item["quando"] != atual["quando"]:
            self._acompanhar(atual, item, novos)
        lembrete_novo = item["lembrar_em"] != atual["lembrar_em"]
        if lembrete_novo:
            item["avisado"] = 0
        if "concluido" in dados:
            if not isinstance(dados["concluido"], bool):
                raise ErroAgenda("concluido precisa ser verdadeiro ou falso.")
            item["concluido_em"] = (atual["concluido_em"] or agora_texto()) if dados["concluido"] else None
        self._conferir(item, lembrete_novo)
        self._banco._executar(
            "UPDATE itens SET titulo = :titulo, quando = :quando, fim = :fim, nota = :nota, "
            "lembrar_em = :lembrar_em, avisado = :avisado, concluido_em = :concluido_em WHERE id = :id",
            nomeados=item)
        return self.obter(item_id)

    @staticmethod
    def _acompanhar(atual: dict, item: dict, novos: dict) -> None:
        """Quando a data muda, lembrete e término andam junto, a menos que tenham sido informados."""
        antiga, nova = atual["quando"], item["quando"]
        mesma_forma = bool(antiga and nova) and ("T" in antiga) == ("T" in nova)
        quanto = datetime.fromisoformat(nova) - datetime.fromisoformat(antiga) if mesma_forma else None
        if "fim" not in novos and atual["fim"]:
            item["fim"] = _somar(atual["fim"], quanto) if mesma_forma else None
        if "lembrar_em" not in novos and (atual["lembrar_em"] or item["tipo"] == "evento"):
            movido = _somar(atual["lembrar_em"], quanto) if mesma_forma and atual["lembrar_em"] else None
            if atual["lembrar_em"] or not antiga or "T" not in antiga:
                item["lembrar_em"] = movido if movido and movido > agora_texto() else _lembrete_padrao(nova)

    def apagar(self, item_id: int) -> dict:
        self.obter(item_id)
        self._banco._executar("UPDATE itens SET apagado_em = ? WHERE id = ?", agora_texto(), item_id)
        return self.obter(item_id)

    def restaurar(self, item_id: int) -> dict:
        self.obter(item_id)
        self._banco._executar("UPDATE itens SET apagado_em = NULL WHERE id = ?", item_id)
        return self.obter(item_id)

    def listar(self, de: str | None = None, ate: str | None = None, concluidos: bool = False) -> list[dict]:
        """Com datas, só itens com data dentro do período (inclusive o último dia)."""
        de, ate = _data("de", de), _data("ate", ate)
        filtros, args = ["apagado_em IS NULL"], []
        if not concluidos:
            filtros.append("concluido_em IS NULL")
        if de:
            filtros.append("COALESCE(fim, quando) >= ?")
            args.append(de)
        if ate:
            filtros.append("quando <= ?")
            args.append(ate if "T" in ate else ate + "T23:59")
        return self._banco._linhas(
            f"SELECT * FROM itens WHERE {' AND '.join(filtros)} "
            f"ORDER BY quando IS NULL, quando, id LIMIT {MAX_LISTA}", *args)

    def da_tela(self) -> dict:
        """Tarefas abertas ou concluídas hoje, e eventos de hoje em diante."""
        hoje = agora_texto()[:10]
        tarefas = self._banco._linhas(
            "SELECT * FROM itens WHERE tipo = 'tarefa' AND apagado_em IS NULL "
            "AND (concluido_em IS NULL OR concluido_em >= ?) "
            "ORDER BY concluido_em IS NOT NULL, quando IS NULL, quando, id LIMIT 300", hoje)
        eventos = self._banco._linhas(
            "SELECT * FROM itens WHERE tipo = 'evento' AND apagado_em IS NULL "
            "AND COALESCE(fim, quando) >= ? ORDER BY quando, id LIMIT 300", hoje)
        return {"tarefas": tarefas, "eventos": eventos}

    def lembretes(self) -> list[dict]:
        return self._banco._linhas(
            "SELECT * FROM itens WHERE lembrar_em <= ? AND avisado = 0 AND apagado_em IS NULL "
            "AND concluido_em IS NULL ORDER BY lembrar_em", agora_texto())

    def dispensar_lembrete(self, item_id: int, adiar_minutos: int | None = None) -> dict:
        self.obter(item_id)
        if adiar_minutos is None:
            self._banco._executar("UPDATE itens SET avisado = 1 WHERE id = ?", item_id)
        else:
            self._banco._executar("UPDATE itens SET lembrar_em = ?, avisado = 0 WHERE id = ?",
                                  _somar(agora_texto(), timedelta(minutes=adiar_minutos)), item_id)
        return self.obter(item_id)


# --- ferramentas do Claude ---------------------------------------------------
_QUANDO = "Data AAAA-MM-DD (dia inteiro) ou data e hora AAAA-MM-DDTHH:MM, no horário local."
_LEMBRAR = ("Quando avisar o usuário, AAAA-MM-DDTHH:MM. Em 'me lembra às 15h', use 15h. "
            "Se omitido, eventos com hora avisam 10 minutos antes; use null para não avisar.")
_CAMPOS = {
    "titulo": {"type": "string", "description": "Curto e claro, sem a data. Ex.: Reunião com a Paula"},
    "quando": {"type": ["string", "null"], "description": _QUANDO + " Em tarefas é o prazo."},
    "fim": {"type": ["string", "null"], "description": "Término, AAAA-MM-DDTHH:MM, só se o usuário disser."},
    "nota": {"type": "string", "description": "Local, link ou detalhe que o usuário tenha dado."},
    "lembrar_em": {"type": ["string", "null"], "description": _LEMBRAR},
}
_ID = {"type": "integer", "description": "id do item, como aparece na lista"}


def _ferramenta(nome: str, descricao: str, campos: dict, exigidos: list[str]) -> dict:
    return {"name": nome, "description": descricao, "input_schema": {
        "type": "object", "properties": campos, "required": exigidos, "additionalProperties": False}}


FERRAMENTAS = [
    _ferramenta("criar_item", "Cria uma tarefa (algo a fazer) ou um evento (compromisso com data marcada).",
                {"tipo": {"type": "string", "enum": list(TIPOS)}, **_CAMPOS}, ["tipo", "titulo"]),
    _ferramenta("alterar_item", "Muda um item existente. Envie só o que muda. Use concluido para marcar uma "
                "tarefa como feita ou reabri-la. Ao mudar 'quando', lembrete e término acompanham.",
                {"id": _ID, **_CAMPOS, "concluido": {"type": "boolean"}}, ["id"]),
    _ferramenta("apagar_item", "Apaga um item. O usuário pode desfazer.", {"id": _ID}, ["id"]),
    _ferramenta("restaurar_item", "Desfaz a exclusão de um item.", {"id": _ID}, ["id"]),
    _ferramenta("listar_itens", "Busca itens por período ou inclui os já concluídos. Os próximos itens em aberto "
                "já estão nas instruções; use só para o que não aparece lá.",
                {"de": {"type": ["string", "null"]}, "ate": {"type": ["string", "null"]},
                 "concluidos": {"type": "boolean"}}, []),
]

ACOES = {"criar_item": "criado", "alterar_item": "alterado", "apagar_item": "apagado", "restaurar_item": "restaurado"}


def _para_claude(item: dict) -> dict:
    campos = ("id", "tipo", "titulo", "quando", "fim", "nota", "lembrar_em", "concluido_em")
    return {c: item[c] for c in campos if item[c]}


def executar(agenda: Agenda, nome: str, dados) -> tuple[str, dict | None]:
    """Roda uma ferramenta. Devolve (texto para o Claude, item alterado). Levanta ErroAgenda."""
    if not isinstance(dados, dict):
        raise ErroAgenda("Entrada inválida.")
    match nome:
        case "criar_item":
            item = agenda.criar(dados)
        case "alterar_item":
            item = agenda.alterar(dados.get("id"), dados)
        case "apagar_item":
            item = agenda.apagar(dados.get("id"))
        case "restaurar_item":
            item = agenda.restaurar(dados.get("id"))
        case "listar_itens":
            itens = agenda.listar(dados.get("de"), dados.get("ate"), dados.get("concluidos") is True)
            return json.dumps([_para_claude(i) for i in itens], ensure_ascii=False), None
        case _:
            raise ErroAgenda(f"Ferramenta desconhecida: {nome}.")
    return json.dumps(_para_claude(item), ensure_ascii=False), item


_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def situacao(agenda: Agenda) -> str:
    """Data atual, próximos dias e itens em aberto. Poupa uma ida e volta na maioria dos pedidos."""
    agora = datetime.now()
    dias = "; ".join(f"{_DIAS[d.weekday()]} {d:%Y-%m-%d}" for d in (agora + timedelta(days=i) for i in range(1, 8)))
    abertos = [i for i in agenda.listar() if i["tipo"] == "tarefa" or (i["fim"] or i["quando"]) >= f"{agora:%Y-%m-%d}"]
    linhas = [json.dumps(_para_claude(i), ensure_ascii=False) for i in abertos[:40]]
    if len(abertos) > 40:
        linhas.append(f"(e mais {len(abertos) - 40}; use listar_itens)")
    return (f"Agora são {agora:%H:%M} de {_DIAS[agora.weekday()]}, {agora:%Y-%m-%d}.\n"
            f"Próximos dias: {dias}.\n\nTarefas e eventos em aberto:\n" + ("\n".join(linhas) or "nenhum"))
