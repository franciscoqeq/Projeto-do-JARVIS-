// Reduz o áudio do microfone para 16 kHz, PCM 16 bits, em blocos de 100 ms.
const TAXA = 16000;
const BLOCO = 1600;

class Captura extends AudioWorkletProcessor {
  constructor() {
    super();
    this.passo = sampleRate / TAXA;
    this.soma = 0;
    this.contagem = 0;
    this.fase = 0;
    this.bloco = new Int16Array(BLOCO);
    this.cheio = 0;
    this.energia = 0;
  }

  process([entrada]) {
    const canal = entrada[0];
    if (!canal) return true;
    for (const amostra of canal) {
      // A média das amostras de cada intervalo serve de filtro passa-baixa simples.
      this.soma += amostra;
      this.contagem++;
      this.fase++;
      if (this.fase >= this.passo) {
        this.fase -= this.passo;
        const v = Math.max(-1, Math.min(1, this.soma / this.contagem));
        this.soma = this.contagem = 0;
        this.energia += v * v;
        this.bloco[this.cheio++] = v < 0 ? v * 32768 : v * 32767;
        if (this.cheio === BLOCO) {
          const nivel = Math.sqrt(this.energia / BLOCO);
          this.port.postMessage({ pcm: this.bloco.buffer, nivel }, [this.bloco.buffer]);
          this.bloco = new Int16Array(BLOCO);
          this.cheio = this.energia = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("captura", Captura);
