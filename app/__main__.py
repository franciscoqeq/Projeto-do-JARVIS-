import logging
import mimetypes
import threading
import webbrowser

import uvicorn

from .config import ler_config
from .plano import isolar_ambiente
from .segredos import recolher_do_ambiente
from .servidor import criar_app


def principal() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for ruidoso in ("httpx", "httpx2", "httpcore", "websockets"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    # O registro do Windows às vezes associa .js a text/plain, e o navegador recusa módulos.
    mimetypes.add_type("text/javascript", ".js")
    config = ler_config()
    recolher_do_ambiente()
    isolar_ambiente()
    endereco = f"http://127.0.0.1:{config.porta}"
    print(f"\n  Jarvis em {endereco}\n  Para encerrar, feche esta janela ou tecle Ctrl+C.\n")
    threading.Timer(1.2, webbrowser.open, [endereco]).start()
    uvicorn.run(criar_app(config), host="127.0.0.1", port=config.porta, log_level="warning")


if __name__ == "__main__":
    principal()
