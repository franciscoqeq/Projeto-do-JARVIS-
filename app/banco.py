"""Histórico, preferências e consumo em SQLite. Áudio nunca é gravado."""
import json
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS preferencias (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversas (
    id INTEGER PRIMARY KEY, titulo TEXT NOT NULL,
    criada_em REAL NOT NULL, atualizada_em REAL NOT NULL);
CREATE TABLE IF NOT EXISTS mensagens (
    id INTEGER PRIMARY KEY,
    conversa_id INTEGER NOT NULL REFERENCES conversas(id) ON DELETE CASCADE,
    papel TEXT NOT NULL CHECK (papel IN ('user', 'assistant')),
    texto TEXT NOT NULL,
    ouvido TEXT,               -- parte falada antes de uma interrupção; NULL = tudo
    origem TEXT NOT NULL CHECK (origem IN ('voz', 'texto')),
    interrompida INTEGER NOT NULL DEFAULT 0,
    criada_em REAL NOT NULL);
CREATE INDEX IF NOT EXISTS mensagens_por_conversa ON mensagens (conversa_id, id);
CREATE TABLE IF NOT EXISTS itens (
    id INTEGER PRIMARY KEY,
    tipo TEXT NOT NULL CHECK (tipo IN ('tarefa', 'evento')),
    titulo TEXT NOT NULL,
    quando TEXT, fim TEXT,
    nota TEXT NOT NULL DEFAULT '',
    lembrar_em TEXT,
    avisado INTEGER NOT NULL DEFAULT 0,
    concluido_em TEXT, apagado_em TEXT,
    criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agentes (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL, papel TEXT NOT NULL DEFAULT '',
    pasta TEXT NOT NULL,
    origem TEXT UNIQUE,        -- conversa do Claude Code de onde veio
    sessao TEXT,               -- conversa em que as ordens do Jarvis rodam
    ultima_ordem TEXT, resultado TEXT, terminou_em REAL,
    oculto INTEGER NOT NULL DEFAULT 0,
    criado_em REAL NOT NULL);
CREATE TABLE IF NOT EXISTS uso (
    dia TEXT PRIMARY KEY,
    caracteres INTEGER NOT NULL DEFAULT 0,
    segundos_mic REAL NOT NULL DEFAULT 0);
"""

PREFERENCIAS_PADRAO = {
    "voice_id": None,
    "voz_nome": None,
    "modelo": "eleven_flash_v2_5",
    "velocidade": 1.0,
    "estabilidade": 0.5,
    "estilo": 0.0,
    "resposta_falada": True,
    "consentimento_em": None,
    "cerebro": "api",
}


class Banco:
    def __init__(self, caminho: Path | str):
        if caminho != ":memory:":
            Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(caminho, check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")
        self._con.executescript(ESQUEMA)
        self._trava = threading.Lock()

    def fechar(self) -> None:
        self._con.close()

    def _executar(self, sql: str, *args, nomeados: dict | None = None) -> sqlite3.Cursor:
        with self._trava, self._con:
            return self._con.execute(sql, nomeados if nomeados is not None else args)

    def _linhas(self, sql: str, *args) -> list[dict]:
        with self._trava:
            return [dict(linha) for linha in self._con.execute(sql, args)]

    # preferências
    def preferencias(self) -> dict:
        salvas = {l["chave"]: json.loads(l["valor"]) for l in self._linhas("SELECT * FROM preferencias")}
        return {**PREFERENCIAS_PADRAO, **{k: v for k, v in salvas.items() if k in PREFERENCIAS_PADRAO}}

    def salvar_preferencias(self, novas: dict) -> dict:
        for chave, valor in novas.items():
            if chave not in PREFERENCIAS_PADRAO:
                raise KeyError(chave)
            self._executar(
                "INSERT INTO preferencias VALUES (?, ?) "
                "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor", chave, json.dumps(valor))
        return self.preferencias()

    # conversas
    def criar_conversa(self, primeira_mensagem: str) -> dict:
        titulo = " ".join(primeira_mensagem.split())
        titulo = titulo if len(titulo) <= 60 else titulo[:59].rstrip() + "…"
        agora = time.time()
        cur = self._executar("INSERT INTO conversas (titulo, criada_em, atualizada_em) VALUES (?, ?, ?)",
                             titulo, agora, agora)
        return {"id": cur.lastrowid, "titulo": titulo}

    def conversa(self, conversa_id: int) -> dict | None:
        achadas = self._linhas("SELECT * FROM conversas WHERE id = ?", conversa_id)
        return achadas[0] if achadas else None

    def conversas(self) -> list[dict]:
        return self._linhas("SELECT * FROM conversas ORDER BY atualizada_em DESC, id DESC LIMIT 200")

    def apagar_conversa(self, conversa_id: int) -> bool:
        return self._executar("DELETE FROM conversas WHERE id = ?", conversa_id).rowcount > 0

    def adicionar_mensagem(self, conversa_id: int, papel: str, texto: str, origem: str,
                           ouvido: str | None = None, interrompida: bool = False) -> int:
        agora = time.time()
        cur = self._executar(
            "INSERT INTO mensagens (conversa_id, papel, texto, ouvido, origem, interrompida, criada_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            conversa_id, papel, texto, ouvido, origem, int(interrompida), agora)
        self._executar("UPDATE conversas SET atualizada_em = ? WHERE id = ?", agora, conversa_id)
        return cur.lastrowid

    def marcar_interrompida(self, mensagem_id: int, ouvido: str) -> None:
        self._executar("UPDATE mensagens SET interrompida = 1, ouvido = ? WHERE id = ?", ouvido, mensagem_id)

    def mensagens(self, conversa_id: int) -> list[dict]:
        return self._linhas("SELECT * FROM mensagens WHERE conversa_id = ? ORDER BY id", conversa_id)

    def resumo(self) -> dict:
        """Totais e as mensagens mais recentes, para o mapa de memória do painel."""
        hoje = datetime.combine(date.today(), datetime.min.time()).timestamp()
        totais = self._linhas(
            "SELECT (SELECT COUNT(*) FROM conversas) AS conversas, COUNT(*) AS mensagens, "
            "COALESCE(SUM(criada_em >= ?), 0) AS hoje FROM mensagens", hoje)[0]
        pontos = self._linhas(
            "SELECT id, conversa_id, papel, LENGTH(texto) AS tamanho FROM mensagens ORDER BY id DESC LIMIT 60")
        return {**totais, "pontos": pontos[::-1]}

    # consumo
    def uso_hoje(self) -> dict:
        linhas = self._linhas("SELECT caracteres, segundos_mic FROM uso WHERE dia = ?", date.today().isoformat())
        return linhas[0] if linhas else {"caracteres": 0, "segundos_mic": 0.0}

    def somar_uso(self, caracteres: int = 0, segundos_mic: float = 0.0) -> None:
        self._executar(
            "INSERT INTO uso VALUES (?, ?, ?) ON CONFLICT (dia) DO UPDATE SET "
            "caracteres = caracteres + excluded.caracteres, segundos_mic = segundos_mic + excluded.segundos_mic",
            date.today().isoformat(), caracteres, segundos_mic)
