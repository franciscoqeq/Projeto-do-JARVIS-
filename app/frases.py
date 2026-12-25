"""Divide o texto que chega do modelo em frases prontas para serem faladas."""
import re

MINIMO, MAXIMO = 24, 220
_FIM = re.compile(r"[.!?…:;]+[\"')\]]*\s+|\n+")
_ABREVIACAO = re.compile(r"\b(?:srs?|sras?|dra?s?|profa?|exmo|av|art|etc|ex|n|p|pág|tel|vol)\.\s*$", re.I)
_MARCACAO = re.compile(r"[*_`#]+|^\s*[-•]\s+", re.M)


def limpar(texto: str) -> str:
    return " ".join(_MARCACAO.sub("", texto).split())


class Segmentador:
    def __init__(self):
        self._resto = ""

    def adicionar(self, pedaco: str) -> list[str]:
        self._resto += pedaco
        prontas = []
        while (corte := self._corte()) is not None:
            frase, self._resto = limpar(self._resto[:corte]), self._resto[corte:]
            if frase:
                prontas.append(frase)
        return prontas

    def _corte(self) -> int | None:
        for fim in _FIM.finditer(self._resto):
            if fim.end() >= MINIMO and not _ABREVIACAO.search(self._resto[:fim.end()]):
                return fim.end()
        if len(self._resto) > MAXIMO:
            janela = self._resto[:MAXIMO]
            virgula = janela.rfind(", ")
            espaco = janela.rfind(" ")
            return (virgula + 2) if virgula > MINIMO else (espaco + 1 if espaco > 0 else MAXIMO)
        return None

    def final(self) -> str:
        frase, self._resto = limpar(self._resto), ""
        return frase if re.search(r"\w", frase) else ""
