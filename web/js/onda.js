// Linha do tempo do som: coral é você, azul é o assistente.
const PASSO = 6;

export class Onda {
  constructor(tela, lerNiveis) {
    this.tela = tela;
    this.ler = lerNiveis;
    this.historico = [];
    this.calma = matchMedia("(prefers-reduced-motion: reduce)");
  }

  iniciar() {
    if (this.quadro) return;
    this.ultimo = 0;
    const desenhar = (t) => {
      this.quadro = requestAnimationFrame(desenhar);
      if (t - this.ultimo < (this.calma.matches ? 400 : 50)) return;
      this.ultimo = t;
      this.#avancar();
    };
    this.quadro = requestAnimationFrame(desenhar);
  }

  parar() {
    cancelAnimationFrame(this.quadro);
    this.quadro = null;
    this.historico = [];
  }

  #avancar() {
    const { voce, assistente } = this.ler();
    this.historico.push({ n: Math.min(1, Math.max(voce, assistente) * 5), voce: voce > assistente });
    const { clientWidth: l, clientHeight: a } = this.tela;
    const escala = devicePixelRatio || 1;
    if (this.tela.width !== Math.round(l * escala)) {
      this.tela.width = Math.round(l * escala);
      this.tela.height = Math.round(a * escala);
    }
    const c = this.tela.getContext("2d");
    c.setTransform(escala, 0, 0, escala, 0, 0);
    c.clearRect(0, 0, l, a);
    const colunas = Math.ceil(l / PASSO);
    this.historico = this.historico.slice(-colunas);
    const [coral, azul] = this.#cores();
    c.lineCap = "round";
    c.lineWidth = 3;
    for (let i = 0; i < colunas; i++) {
      const ponto = this.historico[this.historico.length - colunas + i];
      const altura = Math.max(1, (ponto?.n ?? 0) * (a - 8));
      c.strokeStyle = ponto?.voce ? coral : azul;
      c.globalAlpha = altura > 2 ? 1 : 0.35;
      c.beginPath();
      c.moveTo(i * PASSO + 3, (a - altura) / 2);
      c.lineTo(i * PASSO + 3, (a + altura) / 2);
      c.stroke();
    }
  }

  #cores() {
    // Resolve light-dark() para uma cor que o canvas entende.
    this.sonda ??= [document.createElement("i"), document.createElement("i")].map((el, i) => {
      el.style.color = `var(${["--coral", "--azul"][i]})`;
      el.hidden = true;
      document.body.append(el);
      return el;
    });
    return this.sonda.map((el) => getComputedStyle(el).color);
  }
}
