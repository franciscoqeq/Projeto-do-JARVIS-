"""Servidores falsos para os testes. Imitam os protocolos documentados da
ElevenLabs e da Anthropic. O aplicativo nunca os usa por conta própria."""
import array
import asyncio
import base64
import io
import json
import math
import wave

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

CHAVE_BOA = "chave-de-teste-eleven-1234"
CHAVE_SEM_PERMISSAO = "chave-de-teste-restrita-9"
CHAVE_CLAUDE = "chave-de-teste-claude-5678"
MS_POR_LETRA = 50

VOZES = [
    {"voice_id": "vozAna", "name": "Ana", "category": "premade", "description": "Calma",
     "labels": {"language": "pt", "accent": "brasileiro", "gender": "feminina"}},
    {"voice_id": "vozJohn", "name": "John", "category": "premade", "labels": {"language": "en", "accent": "americano"}},
    {"voice_id": "vozClone", "name": "Clone", "category": "cloned", "labels": {"language": "pt"}},
]


def _erro(status, motivo, mensagem):
    return JSONResponse({"detail": {"type": "x", "code": motivo, "status": motivo, "message": mensagem}}, status)


class Falsos:
    def __init__(self):
        self.resposta = "Olá, tudo bem com você? Hoje o dia está bonito. Quer conversar mais um pouco?"
        self.atraso = 0.0              # entre pedaços do Claude
        self.erro_fala = None          # ex.: "quota_exceeded"
        self.pedidos_claude = []
        self.falas = []                # {"query", "mensagens", "chave", "fechada"}
        self.tokens = []
        self.recusar = False
        self.sem_creditos = False
        self.verificacoes = 0
        self.roteiro = []              # respostas com blocos: "texto" ou ("ferramenta", {entrada})
        self.fala_escutada = ["Que horas", "Que horas são agora?"]

    def _autenticar(self, request):
        chave = request.headers.get("xi-api-key")
        if chave not in (CHAVE_BOA, CHAVE_SEM_PERMISSAO):
            return _erro(401, "invalid_api_key", "Invalid API key")

    async def vozes(self, request):
        if e := self._autenticar(request):
            return e
        ids, busca = request.query_params.getlist("voice_ids"), request.query_params.get("search", "").lower()
        achadas = [v for v in VOZES if (not ids or v["voice_id"] in ids) and busca in v["name"].lower()]
        return JSONResponse({"voices": achadas, "has_more": False, "total_count": 0})

    async def plano(self, request):
        if e := self._autenticar(request):
            return e
        if request.headers["xi-api-key"] == CHAVE_SEM_PERMISSAO:
            return _erro(401, "missing_permissions", "The API key you used is missing the permission user_read")
        return JSONResponse({"tier": "starter", "character_count": 1200, "character_limit": 30000, "status": "active"})

    async def token(self, request):
        if e := self._autenticar(request):
            return e
        self.tokens.append(int(request.query_params["max_session_duration_seconds"]))
        return JSONResponse({"token": f"sutkn_{len(self.tokens)}"})

    async def amostra(self, request):
        if e := self._autenticar(request):
            return e
        self.falas.append({"amostra": await request.json(), "voz": request.path_params["voz"]})
        arquivo = io.BytesIO()
        with wave.open(arquivo, "wb") as w:  # o navegador reconhece o WAV pelo conteúdo
            w.setparams((1, 2, 24000, 0, "NONE", ""))
            w.writeframes(bytes(48000))
        return Response(arquivo.getvalue(), media_type="audio/mpeg")

    async def fala(self, ws):
        await ws.accept()
        reg = {"query": dict(ws.query_params), "voz": ws.path_params["voz"], "mensagens": [],
               "chave": ws.headers.get("xi-api-key"), "fechada": False}
        self.falas.append(reg)
        if self.erro_fala or reg["chave"] not in (CHAVE_BOA, CHAVE_SEM_PERMISSAO):
            motivo = self.erro_fala or "invalid_api_key"
            await ws.send_json({"message": motivo, "error": motivo, "code": 1008})
            return await ws.close(1008, motivo)
        fase = 0
        try:
            while True:
                m = await ws.receive_json()
                reg["mensagens"].append(m)
                if m["text"] == "":
                    await ws.send_json({"isFinal": True})
                    return await ws.close()
                if m["text"] == " ":
                    continue
                n = len(m["text"]) * MS_POR_LETRA * 24
                pcm = array.array("h", (int(6000 * math.sin((fase + i) * 2 * math.pi * 220 / 24000)) for i in range(n)))
                fase += n
                await ws.send_json({"audio": base64.b64encode(pcm.tobytes()).decode(), "alignment": {
                    "chars": list(m["text"]),
                    "charStartTimesMs": [i * MS_POR_LETRA for i in range(len(m["text"]))],
                    "charDurationsMs": [MS_POR_LETRA] * len(m["text"])}})
        except WebSocketDisconnect:
            reg["fechada"] = True

    async def escuta(self, ws):
        """Transcreve por volume: som alto gera parciais, silêncio gera o texto final."""
        await ws.accept()
        q = ws.query_params
        if not q.get("token", "").startswith("sutkn_") or q.get("model_id") != "scribe_v3_live":
            await ws.send_json({"message_type": "auth_error", "error": "You must be authenticated"})
            return await ws.close()
        await ws.send_json({"message_type": "session_started", "session_id": "1", "config": {}})
        altos = baixos = 0
        try:
            while True:
                m = await ws.receive_json()
                assert set(m) == {"message_type", "audio_base_64", "commit", "sample_rate"}, m.keys()
                pcm = array.array("h", base64.b64decode(m["audio_base_64"]))
                if max(map(abs, pcm), default=0) > 1000:
                    altos, baixos = altos + 1, 0
                    if altos == 3:
                        await ws.send_json({"message_type": "partial_transcript", "text": self.fala_escutada[0]})
                else:
                    baixos += 1
                    if altos >= 3 and baixos == 5:
                        await ws.send_json({"message_type": "committed_transcript", "text": self.fala_escutada[1]})
                        altos = 0
        except WebSocketDisconnect:
            pass

    async def modelo(self, request):
        if request.headers.get("authorization") != f"Bearer {CHAVE_CLAUDE}":
            return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "x"}}, 401)
        return JSONResponse({"type": "model", "id": request.path_params["id"], "display_name": "Claude",
                             "created_at": "2026-01-01T00:00:00Z"})

    async def mensagens(self, request):
        if request.headers.get("authorization") != f"Bearer {CHAVE_CLAUDE}":
            return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "x"}}, 401)
        if self.sem_creditos:
            return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message":
                                 "Your credit balance is too low to access the Anthropic API."}}, 400)
        corpo = await request.json()
        if not corpo.get("stream"):
            self.verificacoes += 1
            return JSONResponse({"id": "msg_0", "type": "message", "role": "assistant", "model": corpo["model"],
                                 "content": [{"type": "text", "text": "Oi"}], "stop_reason": "end_turn",
                                 "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
        self.pedidos_claude.append(corpo)
        blocos = self.roteiro.pop(0) if self.roteiro else [] if self.recusar else [self.resposta]
        motivo = ("refusal" if self.recusar else
                  "tool_use" if any(not isinstance(b, str) for b in blocos) else "end_turn")

        async def eventos():
            def ev(d):
                return f"event: {d['type']}\ndata: {json.dumps(d)}\n\n"
            yield ev({"type": "message_start", "message": {
                "id": "msg_1", "type": "message", "role": "assistant", "model": corpo["model"], "content": [],
                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 0}}})
            for n, bloco in enumerate(blocos):
                fala = isinstance(bloco, str)
                yield ev({"type": "content_block_start", "index": n, "content_block": {"type": "text", "text": ""} if fala
                          else {"type": "tool_use", "id": f"toolu_{len(self.pedidos_claude)}_{n}", "name": bloco[0], "input": {}}})
                texto = bloco if fala else json.dumps(bloco[1])
                for i in range(0, len(texto), 7):
                    if self.atraso:
                        await asyncio.sleep(self.atraso)
                    yield ev({"type": "content_block_delta", "index": n, "delta":
                              {"type": "text_delta", "text": texto[i:i + 7]} if fala
                              else {"type": "input_json_delta", "partial_json": texto[i:i + 7]}})
                yield ev({"type": "content_block_stop", "index": n})
            yield ev({"type": "message_delta", "delta": {"stop_reason": motivo, "stop_sequence": None}, "usage": {"output_tokens": 9}})
            yield ev({"type": "message_stop"})
        return StreamingResponse(eventos(), media_type="text/event-stream")

    async def _controle(self, request):
        for k, v in (await request.json()).items():
            setattr(self, k, v)
        return JSONResponse({"falas": len(self.falas), "tokens": self.tokens, "claude": self.pedidos_claude[-1:]})

    def app(self):
        return Starlette(routes=[
            Route("/v2/voices", self.vozes),
            Route("/v1/user/subscription", self.plano),
            Route("/v1/single-use-token/realtime_scribe", self.token, methods=["POST"]),
            Route("/v1/text-to-speech/{voz}/stream", self.amostra, methods=["POST"]),
            WebSocketRoute("/v1/text-to-speech/{voz}/stream-input", self.fala),
            WebSocketRoute("/v1/speech-to-text/realtime", self.escuta),
            Route("/v1/models/{id}", self.modelo),
            Route("/v1/messages", self.mensagens, methods=["POST"]),
            Route("/controle", self._controle, methods=["POST"]),
        ])


if __name__ == "__main__":
    import sys

    import uvicorn
    uvicorn.run(Falsos().app(), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
