"""Chaves de API: variável de ambiente ou cofre de credenciais do sistema.

No Windows o cofre é o Gerenciador de Credenciais. A chave nunca é gravada em
arquivo nem devolvida ao navegador.
"""
import os

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICO = "assistente-de-voz"
NOMES = {"elevenlabs": "ELEVENLABS_API_KEY", "claude": "ANTHROPIC_API_KEY"}


class CofreIndisponivel(Exception):
    pass


_do_ambiente: dict[str, str] = {}


def recolher_do_ambiente() -> None:
    """Guarda na memória as chaves do ambiente, que os programas abertos pelo Jarvis não devem herdar."""
    for nome in NOMES.values():
        if valor := os.environ.pop(nome, "").strip():
            _do_ambiente[nome] = valor


def obter(servico: str) -> tuple[str | None, str | None]:
    """Devolve (chave, origem), com origem 'ambiente', 'cofre' ou None."""
    nome = NOMES[servico]
    do_ambiente = _do_ambiente.get(nome) or os.environ.get(nome, "").strip()
    if do_ambiente:
        return do_ambiente, "ambiente"
    try:
        do_cofre = keyring.get_password(SERVICO, nome)
    except KeyringError:
        return None, None
    return (do_cofre, "cofre") if do_cofre else (None, None)


def guardar(servico: str, chave: str) -> None:
    try:
        keyring.set_password(SERVICO, NOMES[servico], chave)
    except KeyringError as erro:
        raise CofreIndisponivel from erro


def remover(servico: str) -> None:
    try:
        keyring.delete_password(SERVICO, NOMES[servico])
    except PasswordDeleteError:
        pass  # já não existia
    except KeyringError as erro:
        raise CofreIndisponivel from erro
