import { api } from "./api.js";

const $ = (id) => document.getElementById(id);
const ESTADOS = { parado: "Parado", trabalhando: "Trabalhando", aguardando: "Espera você" };

const criar = (tag, props = {}, ...filhos) => {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...filhos.filter(Boolean));
  return el;
};

/** Central de agentes: lista, ordens, resultados e pedidos de autorização. */
export class Central {
  constructor({ tocarAviso }) {
    this.tocarAviso = tocarAviso;
    this.agentes = [];
    this.pedidosVistos = new Set();
    $("novo-agente").onclick = () => this.#abrirNovo();
    $("fechar-agente").onclick = () => $("agente").close();
    $("fechar-novo").onclick = () => $("agente-novo").close();
    $("form-agente").onsubmit = (e) => { e.preventDefault(); this.#criar(e.target); };
    $("form-ordem").onsubmit = (e) => { e.preventDefault(); this.#ordenar(e.target); };
    $("parar-agente").onclick = () => this.#acao(() => api(`agentes/${this.aberto}/parar`, { metodo: "POST" }));
    $("ocultar-agente").onclick = () => this.#ocultar();
  }

  /** Procura conversas novas do Claude Code; mais lento, por isso só na abertura e quando pedido. */
  async sincronizar() {
    await api("agentes").catch(() => null);
  }

  /** Recebe o resumo que o painel busca a cada poucos segundos. */
  mostrar(agentes, pedidos) {
    const antes = this.agentes.find((a) => a.id === this.aberto);
    this.agentes = agentes;
    this.#lista();
    this.#pedidos(pedidos);
    const agora = agentes.find((a) => a.id === this.aberto);
    if ($("agente").open && agora && JSON.stringify(agora) !== JSON.stringify(antes)) this.#carregar();
  }

  #lista() {
    $("agentes-vazio").hidden = this.agentes.length > 0;
    const foco = document.activeElement?.dataset?.agente;
    $("lista-agentes").replaceChildren(...this.agentes.map((a) => {
      const botao = criar("button", { title: a.nome }, a.nome,
        criar("small", { textContent: a.estado === "trabalhando" ? a.passo : ESTADOS[a.estado] }));
      botao.dataset.agente = a.id;
      botao.onclick = () => this.abrir(a.id);
      return criar("li", { className: a.estado }, botao);
    }));
    if (foco) $("lista-agentes").querySelector(`[data-agente="${foco}"]`)?.focus();
  }

  async abrir(id) {
    this.aberto = id;
    $("erro-agente").hidden = true;
    $("form-ordem").reset();
    await this.#carregar();
    if (!$("agente").open) $("agente").showModal();
  }

  async #carregar() {
    let a;
    try {
      a = await api(`agentes/${this.aberto}`);
    } catch (erro) {
      return this.#erro(erro);
    }
    $("agente-nome").textContent = a.nome;
    $("agente-estado").textContent = a.estado === "trabalhando" ? a.passo : ESTADOS[a.estado];
    $("agente-estado").className = `selo ${a.estado === "parado" ? "" : "ok"}`;
    $("agente-papel").textContent = a.papel
      || "Conversa do Claude Code. As ordens daqui rodam numa cópia, que lembra de tudo o que foi conversado; a original não muda.";
    $("agente-pasta").textContent = a.pasta;
    $("agente-ordem").hidden = !a.ordem;
    $("agente-ordem").textContent = a.ordem ?? "";
    $("agente-resultado").textContent = a.estado !== "parado" ? "Trabalhando…" : a.resultado ?? "Ainda não recebeu ordens pelo Jarvis.";
    const parado = a.estado === "parado";
    $("parar-agente").hidden = parado;
    $("ocultar-agente").hidden = !parado;
    $("form-ordem").querySelector("button").disabled = !parado;
  }

  #erro(erro) {
    $("erro-agente").textContent = erro.message;
    $("erro-agente").hidden = false;
  }

  async #acao(acao) {
    $("erro-agente").hidden = true;
    try {
      await acao();
      await this.#carregar();
      this.aoMudar?.();
      return true;
    } catch (erro) {
      this.#erro(erro);
      return false;
    }
  }

  async #ordenar(form) {
    const ordem = form.ordem.value.trim();
    if (!ordem) return form.ordem.focus();
    if (await this.#acao(() => api(`agentes/${this.aberto}/ordem`, { metodo: "POST", corpo: { ordem } }))) form.reset();
  }

  async #ocultar() {
    const botao = $("ocultar-agente");
    if (botao.dataset.confirmar !== "sim") {
      botao.dataset.confirmar = "sim";
      botao.textContent = "Confirmar: tirar da central";
      botao.onblur = () => { botao.dataset.confirmar = ""; botao.textContent = "Tirar da central"; };
      return;
    }
    try {
      await api(`agentes/${this.aberto}`, { metodo: "DELETE" });
      $("agente").close();
      this.aoMudar?.();
    } catch (erro) {
      this.#erro(erro);
    }
  }

  #abrirNovo() {
    $("form-agente").reset();
    $("erro-novo").hidden = true;
    $("agente-novo").showModal();
  }

  async #criar(form) {
    try {
      const a = await api("agentes", { metodo: "POST", corpo: { nome: form.nome.value, papel: form.papel.value } });
      $("agente-novo").close();
      this.aoMudar?.();
      this.abrir(a.id);
    } catch (erro) {
      $("erro-novo").textContent = erro.message;
      $("erro-novo").hidden = false;
    }
  }

  #pedidos(lista) {
    const caixa = $("pedido");
    const [p] = lista;
    if (!p) {
      if (caixa.open) caixa.close();
      this.pedidoAtual = null;
      return;
    }
    if (!this.pedidosVistos.has(p.id)) {
      this.pedidosVistos.add(p.id);
      this.tocarAviso();
    }
    if (this.pedidoAtual === p.id) return;
    this.pedidoAtual = p.id;
    $("pedido-titulo").textContent = `${p.agente} quer ${p.titulo}`;
    $("pedido-detalhe").textContent = p.detalhe;
    $("pedido-detalhe").scrollTop = 0;
    $("pedido-erro").hidden = true;
    $("pedido-edicoes").hidden = !p.pode_liberar_edicoes;
    const responder = (corpo) => async () => {
      try {
        await api(`pedidos/${p.id}`, { metodo: "POST", corpo });
        this.#pedidos(lista.slice(1));
        this.aoMudar?.();
      } catch (erro) {
        $("pedido-erro").textContent = erro.message;
        $("pedido-erro").hidden = false;
      }
    };
    $("pedido-negar").onclick = responder({ permitir: false });
    $("pedido-permitir").onclick = responder({ permitir: true });
    $("pedido-edicoes").onclick = responder({ permitir: true, liberar_edicoes: true });
    if (!caixa.open) caixa.show(); // sem bloquear a tela: dá para ouvir, falar e consultar antes de decidir
  }
}
