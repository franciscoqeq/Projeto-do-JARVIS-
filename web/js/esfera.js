// A esfera central. O movimento vem do que está acontecendo: em espera ela gira
// devagar, ouvindo cresce com a sua voz, pensando acelera, falando pulsa com a fala.
// Com o mouse por cima, ela se inclina na direção dele e a malha se abre em volta.
const PONTOS = 240;
const GIRO = { espera: 0.12, ouvindo: 0.2, pensando: 1.1, falando: 0.35 };
const ORBITAS = [
  { raio: 1.5, achatar: 0.34, angulo: -0.35, velocidade: 0.22, nos: [0, 2.4] },
  { raio: 1.38, achatar: 0.5, angulo: 0.55, velocidade: -0.17, nos: [1, 4.1] },
  { raio: 1.62, achatar: 0.16, angulo: 0.05, velocidade: 0.13, nos: [3.3, 5.6] },
];

const pontos = Array.from({ length: PONTOS }, (_, i) => {
  const y = 1 - (2 * (i + 0.5)) / PONTOS;
  const r = Math.sqrt(1 - y * y);
  const a = i * Math.PI * (3 - Math.sqrt(5));
  return [r * Math.cos(a), y, r * Math.sin(a)];
});
const ligacoes = [];
for (let i = 0; i < PONTOS; i++) {
  const vizinhos = [];
  for (let j = 0; j < PONTOS; j++) {
    if (j !== i) vizinhos.push([pontos[i].reduce((s, v, k) => s + (v - pontos[j][k]) ** 2, 0), j]);
  }
  vizinhos.sort((a, b) => a[0] - b[0]);
  for (const [, j] of vizinhos.slice(0, 5)) if (i < j) ligacoes.push([i, j]);
}

export class Esfera {
  /** ler() devolve { fase, voce, assistente }, com níveis de 0 a 1. */
  constructor(tela, ler) {
    this.tela = tela;
    this.c = tela.getContext("2d");
    this.ler = ler;
    this.giro = 0;
    this.nivel = 0;
    this.velocidade = GIRO.espera;
    this.tempo = 0;
    this.calma = matchMedia("(prefers-reduced-motion: reduce)");
    this.mouse = { x: 0, y: 0, dentro: false };
    this.incl = { x: 0, y: 0, forca: 0 }; // segue o mouse com suavidade
    tela.addEventListener("pointermove", (e) => {
      const caixa = tela.getBoundingClientRect();
      const [x, y] = [e.clientX - caixa.left, e.clientY - caixa.top];
      if (this.mouse.dentro) this.velocidade += Math.max(-0.5, Math.min(0.5, (x - this.mouse.x) * 0.012));
      this.mouse = { x, y, dentro: true };
    });
    tela.addEventListener("pointerleave", () => { this.mouse.dentro = false; });
    new ResizeObserver(() => this.#medir()).observe(tela);
    const quadro = (agora) => {
      requestAnimationFrame(quadro);
      const passado = agora - (this.ultimo ?? 0);
      if (passado < (this.calma.matches ? 500 : 30)) return;
      this.ultimo = agora;
      this.#desenhar(this.calma.matches ? 0 : Math.min(passado, 100) / 1000);
    };
    requestAnimationFrame(quadro);
  }

  #medir() {
    const escala = Math.min(devicePixelRatio || 1, 2);
    this.l = this.tela.clientWidth;
    this.a = this.tela.clientHeight;
    this.tela.width = Math.round(this.l * escala);
    this.tela.height = Math.round(this.a * escala);
    this.c.setTransform(escala, 0, 0, escala, 0, 0);
  }

  #desenhar(dt) {
    const { c, l, a } = this;
    if (!l || !a) return;
    const { fase, voce, assistente } = this.ler();
    const alvo = Math.min(1, Math.max(voce, assistente) * 4);
    this.nivel += (alvo - this.nivel) * 0.35;
    this.velocidade += (GIRO[fase] - this.velocidade) * 0.06;
    this.giro += this.velocidade * dt;
    this.tempo += dt;
    const cor = fase === "ouvindo" && voce > 0.01 ? "255,156,122" : "53,214,245";
    const { mouse, incl } = this;
    const ativo = mouse.dentro && !this.calma.matches;
    incl.x += ((ativo ? (mouse.x / l) * 2 - 1 : 0) - incl.x) * 0.1;
    incl.y += ((ativo ? (mouse.y / a) * 2 - 1 : 0) - incl.y) * 0.1;
    incl.forca += ((ativo ? 1 : 0) - incl.forca) * 0.12;
    const cx = l / 2 + incl.x * l * 0.04;
    const cy = a * 0.48 + incl.y * a * 0.03;
    const R = Math.min(l * 0.29, a * 0.4) * (1 + this.nivel * 0.08);
    c.clearRect(0, 0, l, a);

    this.#base(cx, cy + R * 1.02, R, cor);
    this.#orbitas(cx, cy, R, false);

    const brilho = c.createRadialGradient(cx, cy, R * 0.15, cx, cy, R * 1.3);
    brilho.addColorStop(0, `rgba(${cor},${0.16 + this.nivel * 0.25})`);
    brilho.addColorStop(0.75, `rgba(20,110,190,${0.14 + this.nivel * 0.12})`);
    brilho.addColorStop(1, "rgba(20,110,190,0)");
    c.fillStyle = brilho;
    c.fillRect(cx - R * 1.3, cy - R * 1.3, R * 2.6, R * 2.6);

    this.#malha(cx, cy, R, cor);
    c.beginPath();
    c.arc(cx, cy, R, 0, 7);
    c.lineWidth = 1.5 + this.nivel * 2;
    c.strokeStyle = `rgba(${cor},.75)`;
    c.stroke();
    this.#orbitas(cx, cy, R, true);
  }

  #malha(cx, cy, R, cor) {
    const { c } = this;
    const { mouse, incl } = this;
    const [volta, queda] = [this.giro + incl.x * 1.5, 0.3 - incl.y * 1.1];
    const [s, k] = [Math.sin(volta), Math.cos(volta)];
    const [si, ki] = [Math.sin(queda), Math.cos(queda)];
    const alcance = R * 0.7;
    const p = pontos.map(([x, y, z]) => {
      const x1 = x * k + z * s;
      const z1 = z * k - x * s;
      const z2 = z1 * ki + y * si;
      let [px, py, perto] = [cx + x1 * R, cy + (y * ki - z1 * si) * R, 0];
      const [dx, dy] = [px - mouse.x, py - mouse.y];
      const d = Math.hypot(dx, dy);
      if (z2 > 0 && d < alcance) {
        perto = (1 - d / alcance) ** 2 * incl.forca;
        px += (dx / (d || 1)) * perto * R * 0.26;
        py += (dy / (d || 1)) * perto * R * 0.26;
      }
      return [px, py, z2, perto];
    });
    // Dois grupos, fundo e frente: poucas trocas de estilo e boa noção de volume.
    for (const [frente, alfa] of [[false, 0.13], [true, 0.42 + this.nivel * 0.3]]) {
      c.beginPath();
      for (const [i, j] of ligacoes) {
        if ((p[i][2] + p[j][2] > 0) !== frente) continue;
        c.moveTo(p[i][0], p[i][1]);
        c.lineTo(p[j][0], p[j][1]);
      }
      c.lineWidth = 0.8;
      c.strokeStyle = `rgba(${cor},${alfa})`;
      c.stroke();
    }
    c.fillStyle = `rgba(200,245,255,.85)`;
    for (const [x, y, z, perto] of p) {
      if (z <= 0.1) continue;
      const lado = 1.6 + z + perto * 5;
      c.fillRect(x - lado / 2, y - lado / 2, lado, lado);
    }
  }

  #orbitas(cx, cy, R, frente) {
    const { c } = this;
    for (const o of ORBITAS) {
      const [ini, fim] = frente ? [0, Math.PI] : [Math.PI, 2 * Math.PI];
      c.beginPath();
      c.ellipse(cx, cy, R * o.raio, R * o.raio * o.achatar, o.angulo, ini, fim);
      c.lineWidth = 1;
      c.strokeStyle = `rgba(110,190,235,${frente ? 0.4 : 0.18})`;
      c.stroke();
      for (const inicio of o.nos) {
        const t = inicio + this.tempo * o.velocidade * (1 + this.velocidade);
        if ((Math.sin(t) > 0) !== frente) continue;
        const [ex, ey] = [Math.cos(t) * R * o.raio, Math.sin(t) * R * o.raio * o.achatar];
        const x = cx + ex * Math.cos(o.angulo) - ey * Math.sin(o.angulo);
        const y = cy + ex * Math.sin(o.angulo) + ey * Math.cos(o.angulo);
        const luz = c.createRadialGradient(x, y, 0, x, y, 9);
        luz.addColorStop(0, "rgba(225,250,255,1)");
        luz.addColorStop(0.3, "rgba(90,215,245,.6)");
        luz.addColorStop(1, "rgba(53,214,245,0)");
        c.fillStyle = luz;
        c.fillRect(x - 9, y - 9, 18, 18);
      }
    }
  }

  #base(cx, y, R, cor) {
    const { c } = this;
    c.lineWidth = 1.6;
    c.setLineDash([1.6, 5]);
    for (let i = 1; i <= 7; i++) {
      const onda = (i + this.tempo * (0.4 + this.nivel * 2)) % 7;
      c.beginPath();
      c.ellipse(cx, y, R * (0.35 + onda * 0.19), R * (0.35 + onda * 0.19) * 0.15, 0, 0, 7);
      c.strokeStyle = `rgba(${cor},${0.5 * (1 - onda / 7)})`;
      c.stroke();
    }
    c.setLineDash([]);
  }
}
