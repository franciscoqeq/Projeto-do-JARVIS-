"""Configuração lida do ambiente. Nenhum valor secreto passa por aqui."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

RAIZ = Path(__file__).resolve().parent.parent
PASTA_WEB = RAIZ / "web"


def carregar_env(caminho: Path = RAIZ / ".env") -> None:
    """Lê um .env simples (NOME=valor). Não sobrescreve o que já está no ambiente."""
    if not caminho.is_file():
        return
    for linha in caminho.read_text(encoding="utf-8-sig").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        nome, valor = linha.split("=", 1)
        valor = valor.strip().strip("\"'")
        if valor:
            os.environ.setdefault(nome.strip(), valor)


def _inteiro(nome: str, padrao: int) -> int:
    texto = os.environ.get(nome, "").strip()
    if not texto:
        return padrao
    try:
        valor = int(texto)
    except ValueError:
        raise SystemExit(f"{nome} precisa ser um número inteiro (recebi {texto!r}).") from None
    if valor <= 0:
        raise SystemExit(f"{nome} precisa ser maior que zero.")
    return valor


@dataclass(frozen=True)
class Config:
    eleven_url: str = "https://api.elevenlabs.io"
    claude_url: str | None = None
    claude_modelo: str = "claude-haiku-5-5"
    modelo_agentes: str = "claude-sonnet-5-6"
    porta: int = 8765
    pasta_dados: Path = field(default_factory=lambda: Path.home() / ".assistente-de-voz")
    limite_caracteres_dia: int = 20_000
    limite_segundos_mic_dia: int = 60 * 60
    limite_segundos_sessao: int = 15 * 60
    limite_mensagens_minuto: int = 20
    tamanho_max_mensagem: int = 4_000

    @property
    def eleven_ws(self) -> str:
        partes = urlsplit(self.eleven_url)
        return f"{'ws' if partes.scheme == 'http' else 'wss'}://{partes.netloc}"


def ler_config() -> Config:
    carregar_env()
    amb = os.environ
    return Config(
        eleven_url=(amb.get("ELEVENLABS_BASE_URL") or Config.eleven_url).rstrip("/"),
        claude_modelo=amb.get("CLAUDE_MODEL") or Config.claude_modelo,
        modelo_agentes=amb.get("MODELO_AGENTES") or Config.modelo_agentes,
        porta=_inteiro("PORTA", Config.porta),
        pasta_dados=Path(amb.get("ASSISTENTE_DADOS") or Path.home() / ".assistente-de-voz"),
        limite_caracteres_dia=_inteiro("LIMITE_CARACTERES_FALA_DIA", Config.limite_caracteres_dia),
        limite_segundos_mic_dia=60 * _inteiro("LIMITE_MINUTOS_MICROFONE_DIA", 60),
        limite_segundos_sessao=60 * _inteiro("LIMITE_MINUTOS_SESSAO", 15),
        limite_mensagens_minuto=_inteiro("LIMITE_MENSAGENS_MINUTO", Config.limite_mensagens_minuto),
    )
