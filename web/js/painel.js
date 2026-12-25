import { api } from "./api.js";

const $ = (id) => document.getElementById(id);
const numero = new Intl.NumberFormat("pt-BR");
const INTERVALO = 3000;

/** Relógio, medidores do computador, consumo e mapa das mensagens. */
export class Painel {
  constructor(aoAtualizar) {
    this.aoAtualizar = aoAtualizar;
  }

  iniciar() {
    this.#relogio();
    setInterval(() => this.#relogio(), 1000);
    new ResizeObserver(() => this.#mapa()).observe($("mapa"));
    this.atualizar();
    setInterval(() => this.atualizar(), INTERVALO); // também em segundo plano, por causa dos lembretes
  }

  #relogio() {
    const agora = new Date();
    const data = agora.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    $("data").textContent = data[0].toUpperCase() + data.slice(1);
    $("hora").textContent = agora.toLocaleTimeString("pt-BR");
  }

  async atualizar() {
    let dados;
    try {
      dados = await api("painel");
    } catch {
      dados = null; // sem servidor não há medida: mostra traço em vez do último valor
    }
    for (const nome of ["cpu", "ram", "disco"]) {
      const v = dados?.maquina[nome];
      const el = $(`a-${nome}`);
      el.querySelector("b").textContent = v === undefined ? "–" : `${Math.round(v)}%`;
      el.querySelector(".valor").style.strokeDasharray = `${v ?? 0} 100`;
      el.classList.toggle("alto", v >= 90);
    }
    if (!dados) return;
    const { memoria, uso } = dados;
    this.aoAtualizar(dados);
    $("m-mensagens").textContent = numero.format(memoria.mensagens);
    $("m-conversas").textContent = numero.format(memoria.conversas);
    $("m-hoje").textContent = numero.format(memoria.hoje);
    $("u-fala").value = (100 * uso.caracteres) / uso.limite_caracteres;
    $("u-fala-texto").textContent = `${numero.format(uso.caracteres)} de ${numero.format(uso.limite_caracteres)} caracteres`;
    $("u-mic").value = (100 * uso.segundos_mic) / uso.limite_segundos_mic;
    $("u-mic-texto").textContent = `${Math.ceil(uso.segundos_mic / 60)} de ${Math.round(uso.limite_segundos_mic / 60)} minutos`;
    this.pontos = memoria.pontos;
    this.#mapa();
  }

  /** Cada ponto é uma mensagem real; as linhas unem as da mesma conversa. */
  #mapa() {
    const tela = $("mapa");
    const { clientWidth: l, clientHeight: a } = tela;
    if (!l || !this.pontos) return;
    const escala = devicePixelRatio || 1;
    tela.width = l * escala;
    tela.height = a * escala;
    const c = tela.getContext("2d");
    c.scale(escala, escala);
    if (!this.pontos.length) {
      c.fillStyle = "#8fb0c8";
      c.font = '13px "Segoe UI", sans-serif';
      c.fillText("Nenhuma mensagem ainda", 0, a / 2);
      return;
    }
    const n = this.pontos.length;
    const pos = this.pontos.map((p, i) => ({
      ...p,
      x: 7 + ((l - 14) * (i + 0.5)) / Math.max(n, 6),
      y: a * (0.5 + 0.36 * Math.sin(p.id * 2.399)),
    }));
    c.strokeStyle = "rgba(53,214,245,.45)";
    c.beginPath();
    for (let i = 1; i < n; i++) {
      if (pos[i].conversa_id !== pos[i - 1].conversa_id) continue;
      c.moveTo(pos[i - 1].x, pos[i - 1].y);
      c.lineTo(pos[i].x, pos[i].y);
    }
    c.stroke();
    for (const p of pos) {
      c.fillStyle = p.papel === "user" ? "#ff9c7a" : "#7fe9ff";
      c.beginPath();
      c.arc(p.x, p.y, 1.6 + Math.min(3, Math.log10(p.tamanho + 1)), 0, 7);
      c.fill();
    }
  }
}
