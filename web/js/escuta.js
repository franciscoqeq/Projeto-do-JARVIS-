// Microfone + transcrição em tempo real, direto do navegador para a ElevenLabs
// com um token de uso único. O áudio não passa pelo servidor local nem é gravado.

const ERROS = {
  auth_error: "A autorização da ElevenLabs para o microfone expirou. Ligue o microfone de novo.",
  quota_exceeded: "Os créditos de transcrição da conta ElevenLabs acabaram.",
  unaccepted_terms: "Aceite os termos do Scribe no painel da ElevenLabs para usar a transcrição.",
  rate_limited: "A ElevenLabs está recebendo pedidos demais. Espere um pouco e ligue o microfone de novo.",
  resource_exhausted: "A transcrição da ElevenLabs está sobrecarregada. Tente de novo em instantes.",
  queue_overflow: "A transcrição da ElevenLabs está sobrecarregada. Tente de novo em instantes.",
  session_time_limit_exceeded: "A sessão de voz chegou ao tempo máximo. Ligue o microfone para continuar.",
  invalid_request: "A ElevenLabs recusou a configuração da transcrição.",
  input_error: "A ElevenLabs não conseguiu ler o áudio do microfone.",
};
// Não encerram a sessão nem precisam de aviso.
const INOFENSIVOS = new Set(["commit_throttled", "insufficient_audio_activity"]);

const CHAVE = "jarvis.microfone";
export const microfoneEscolhido = () => localStorage.getItem(CHAVE) ?? "";
export const escolherMicrofone = (id) => (id ? localStorage.setItem(CHAVE, id) : localStorage.removeItem(CHAVE));

export function mensagemDeMicrofone(erro) {
  if (erro.name === "NotAllowedError") return "O navegador bloqueou o microfone. Libere o acesso no ícone ao lado do endereço.";
  if (erro.name === "NotFoundError") return "Nenhum microfone foi encontrado neste computador.";
  if (erro.name === "NotReadableError") return "O microfone está em uso por outro programa.";
  return "Não consegui abrir o microfone.";
}

function base64(buffer) {
  let texto = "";
  for (const byte of new Uint8Array(buffer)) texto += String.fromCharCode(byte);
  return btoa(texto);
}

export class Escuta {
  /** retornos: { parcial(texto), final(texto), nivel(n), fim({erro, reconectavel}) } */
  constructor(retornos) {
    this.retornos = retornos;
    this.ativa = false;
  }

  async abrirMicrofone() {
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 };
    const escolhido = microfoneEscolhido();
    try {
      this.fluxo = await navigator.mediaDevices.getUserMedia({
        audio: escolhido ? { ...audio, deviceId: { exact: escolhido } } : audio });
    } catch (erro) {
      if (erro.name !== "OverconstrainedError") throw erro;
      this.fluxo = await navigator.mediaDevices.getUserMedia({ audio }); // o escolhido foi desconectado
    }
    this.fluxo.getAudioTracks()[0].onended = () => this.#terminar("O microfone foi desconectado.", false);
    this.contexto = new AudioContext();
    await this.contexto.audioWorklet.addModule("js/captura-worklet.js");
    const captura = new AudioWorkletNode(this.contexto, "captura", { numberOfOutputs: 0 });
    captura.port.onmessage = ({ data }) => this.#audio(data);
    this.contexto.createMediaStreamSource(this.fluxo).connect(captura);
    await this.contexto.resume();
    this.ativa = true;
  }

  get nomeDoMicrofone() {
    return this.fluxo?.getAudioTracks()[0]?.label || "o microfone padrão";
  }

  /** Conecta (ou reconecta) a transcrição, mantendo o microfone aberto. */
  conectar(url) {
    this.#fecharSoquete();
    return new Promise((pronto) => {
      const ws = new WebSocket(url);
      this.ws = ws;
      this.pronta = false;
      ws.onmessage = ({ data }) => {
        const m = JSON.parse(data);
        switch (m.message_type) {
          case "session_started":
            this.pronta = true;
            pronto(true);
            break;
          case "partial_transcript":
            this.retornos.parcial(m.text);
            break;
          case "committed_transcript":
            this.retornos.final(m.text);
            break;
          default:
            if ("error" in m && !INOFENSIVOS.has(m.message_type)) {
              pronto(false);
              this.#terminar(ERROS[m.message_type] ?? "A transcrição da ElevenLabs falhou.", false);
            }
        }
      };
      ws.onclose = () => {
        pronto(false);
        if (this.ws === ws) this.#terminar("A conexão com a transcrição caiu.", true);
      };
    });
  }

  #audio({ pcm, nivel }) {
    this.retornos.nivel(nivel);
    if (this.pronta && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({
        message_type: "input_audio_chunk", audio_base_64: base64(pcm), commit: false, sample_rate: 16000,
      }));
    }
  }

  #fecharSoquete() {
    const ws = this.ws;
    this.ws = null;
    this.pronta = false;
    ws?.close();
  }

  #terminar(erro, reconectavel) {
    this.#fecharSoquete();
    if (this.ativa) this.retornos.fim({ erro, reconectavel });
  }

  /** Solta o microfone de verdade: o indicador do navegador apaga. */
  fechar() {
    this.ativa = false;
    this.#fecharSoquete();
    this.fluxo?.getTracks().forEach((t) => { t.onended = null; t.stop(); });
    this.contexto?.close().catch(() => {});
    this.fluxo = this.contexto = null;
  }
}
