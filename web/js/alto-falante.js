// Toca o PCM que chega em pedaços, sem emendas, e sabe quanto já foi ouvido.
const TAXA = 24000;

export class AltoFalante {
  constructor(aoTerminar) {
    this.aoTerminar = aoTerminar;
    this.partes = [];
    this.fim = 0;
  }

  /** Precisa ser chamado a partir de um clique, por exigência dos navegadores. */
  async preparar() {
    if (!this.contexto) {
      this.contexto = new AudioContext({ sampleRate: TAXA });
      this.medidor = this.contexto.createAnalyser();
      this.medidor.fftSize = 512;
      this.medidor.connect(this.contexto.destination);
      this.amostras = new Float32Array(this.medidor.fftSize);
    }
    await this.contexto.resume();
  }

  get tocando() { return this.partes.some((p) => !p.acabou); }

  tocar(pcm) {
    if (!this.contexto || !pcm.length) return;
    const audio = this.contexto.createBuffer(1, pcm.length, TAXA);
    const canal = audio.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) canal[i] = pcm[i] / 32768;
    const no = this.contexto.createBufferSource();
    no.buffer = audio;
    no.connect(this.medidor);
    // Uma folga curta no início evita cortes se o segundo pedaço atrasar.
    const inicio = Math.max(this.fim, this.contexto.currentTime + (this.tocando ? 0 : 0.06));
    const parte = { no, inicio, duracao: audio.duration, acabou: false };
    this.partes.push(parte);
    this.fim = inicio + audio.duration;
    no.onended = () => {
      parte.acabou = true;
      if (!this.tocando) this.aoTerminar();
    };
    no.start(inicio);
  }

  /** Dois toques curtos de lembrete. Só soa se a página já recebeu um clique. */
  async sino() {
    try {
      this.avisos ??= new AudioContext();
      await this.avisos.resume();
    } catch {
      return;
    }
    const c = this.avisos;
    [880, 1318.5].forEach((nota, i) => {
      const [tom, volume, t] = [c.createOscillator(), c.createGain(), c.currentTime + i * 0.18];
      tom.frequency.value = nota;
      volume.gain.setValueAtTime(0.0001, t);
      volume.gain.exponentialRampToValueAtTime(0.22, t + 0.015);
      volume.gain.exponentialRampToValueAtTime(0.0001, t + 0.7);
      tom.connect(volume).connect(c.destination);
      tom.start(t);
      tom.stop(t + 0.75);
    });
  }

  get msOuvidos() {
    const agora = this.contexto?.currentTime ?? 0;
    return 1000 * this.partes.reduce((s, p) => s + Math.max(0, Math.min(p.duracao, agora - p.inicio)), 0);
  }

  /** Silencia na hora e zera a contagem para a próxima resposta. */
  parar() {
    for (const { no, acabou } of this.partes) {
      no.onended = null;
      if (!acabou) no.stop();
    }
    this.partes = [];
    this.fim = 0;
  }

  get nivel() {
    if (!this.tocando) return 0;
    this.medidor.getFloatTimeDomainData(this.amostras);
    return Math.sqrt(this.amostras.reduce((s, v) => s + v * v, 0) / this.amostras.length);
  }
}
