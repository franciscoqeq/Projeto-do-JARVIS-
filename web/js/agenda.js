import { api } from "./api.js";

const $ = (id) => document.getElementById(id);
const HORA = { hour: "2-digit", minute: "2-digit" };
const ACOES = {
  criado: { tarefa: "Tarefa anotada", evento: "Marcado na agenda" },
  alterado: { tarefa: "Tarefa alterada", evento: "Compromisso alterado" },
  concluido: { tarefa: "Tarefa concluída", evento: "Compromisso concluído" },
  reaberto: { tarefa: "Tarefa reaberta", evento: "Compromisso reaberto" },
  apagado: { tarefa: "Tarefa apagada", evento: "Compromisso apagado" },
  restaurado: { tarefa: "Tarefa recuperada", evento: "Compromisso recuperado" },
};

const criar = (tag, props = {}, ...filhos) => {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...filhos.filter(Boolean));
  return el;
};
const local = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const comHora = (quando) => quando?.includes("T");
const paraData = (quando) => new Date(comHora(quando) ? quando : `${quando}T00:00`);
const hora = (quando) => paraData(quando).toLocaleTimeString("pt-BR", HORA);

export function dia(quando) {
  const d = paraData(quando);
  const distancia = Math.round((paraData(local(d)) - paraData(local(new Date()))) / 864e5);
  if (distancia >= -1 && distancia <= 1) return ["Ontem", "Hoje", "Amanhã"][distancia + 1];
  const texto = d.toLocaleDateString("pt-BR", {
    weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() !== new Date().getFullYear() && { year: "numeric" }) });
  return texto[0].toUpperCase() + texto.slice(1);
}
const diaHora = (quando) => dia(quando) + (comHora(quando) ? `, ${hora(quando)}` : "");
const atrasada = (i) => i.quando && !i.concluido_em
  && (comHora(i.quando) ? paraData(i.quando) < new Date() : i.quando < local(new Date()));

/** Tarefas, compromissos e lembretes na tela. */
export class Agenda {
  constructor({ tocarAviso }) {
    this.tocarAviso = tocarAviso;
    this.avisados = new Set();
    this.dados = { tarefas: [], eventos: [] };
    for (const tipo of ["tarefa", "evento"]) {
      const form = $(`form-${tipo}`);
      form.onsubmit = (e) => { e.preventDefault(); this.#enviar(tipo, form); };
      form.querySelector(".cancelar").onclick = () => this.#editar(tipo, null);
    }
    for (const aba of document.querySelectorAll("[role=tab]")) {
      aba.onclick = () => this.abrir(aba.dataset.aba);
      aba.onkeydown = (e) => {
        const passo = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
        if (!passo) return;
        const abas = [...document.querySelectorAll("[role=tab]")];
        const alvo = abas[(abas.indexOf(aba) + passo + abas.length) % abas.length];
        this.abrir(alvo.dataset.aba);
        alvo.focus();
      };
    }
    $("permitir-avisos").onclick = async () => {
      await Notification.requestPermission();
      this.#mostrarPermissao();
    };
    this.#mostrarPermissao();
  }

  abrir(nome) {
    for (const aba of document.querySelectorAll("[role=tab]")) {
      const ativa = aba.dataset.aba === nome;
      aba.setAttribute("aria-selected", ativa);
      aba.tabIndex = ativa ? 0 : -1;
      $(`aba-${aba.dataset.aba}`).hidden = !ativa;
    }
  }

  async atualizar() {
    try {
      this.dados = await api("itens");
    } catch {
      return; // o painel já mostra que o servidor não responde
    }
    this.#desenhar();
  }

  /** Aviso curto na conversa quando o Jarvis mexe na agenda. */
  cartao(acao, item) {
    const el = criar("p", { className: "acao" },
      criar("b", { textContent: ACOES[acao][item.tipo] }), item.titulo,
      item.quando && criar("small", { textContent: diaHora(item.quando) }));
    if (acao === "apagado") {
      const desfazer = criar("button", { className: "botao", textContent: "Desfazer" });
      desfazer.onclick = () => this.#tentar(item.tipo, async () => {
        await api(`itens/${item.id}/restaurar`, { metodo: "POST" });
        el.replaceWith(this.cartao("restaurado", item));
      });
      el.append(desfazer);
    }
    return el;
  }

  async #tentar(tipo, acao) {
    const erro = $(`erro-${tipo}`);
    erro.hidden = true;
    try {
      await acao();
      await this.atualizar();
      return true;
    } catch (e) {
      erro.textContent = e.message;
      erro.hidden = false;
      return false;
    }
  }

  async #enviar(tipo, form) {
    const titulo = form.titulo.value.trim();
    if (!titulo) return form.titulo.focus();
    const quando = (form.data.value && form.hora.value ? `${form.data.value}T${form.hora.value}` : form.data.value) || null;
    const id = this.editando?.tipo === tipo ? this.editando.id : null;
    const ok = await this.#tentar(tipo, () => (id
      ? api(`itens/${id}`, { metodo: "PATCH", corpo: { titulo, quando } })
      : api("itens", { metodo: "POST", corpo: { tipo, titulo, quando } })));
    if (ok) this.#editar(tipo, null);
  }

  #editar(tipo, item) {
    const form = $(`form-${tipo}`);
    this.editando = item;
    form.titulo.value = item?.titulo ?? "";
    form.data.value = item?.quando?.slice(0, 10) ?? "";
    form.hora.value = comHora(item?.quando) ? item.quando.slice(11) : "";
    form.querySelector(".principal").textContent = item ? "Salvar" : "Adicionar";
    form.querySelector(".cancelar").hidden = !item;
    if (item) form.titulo.focus();
  }

  #linha(item) {
    const tarefa = item.tipo === "tarefa";
    const feito = Boolean(item.concluido_em);
    const marca = tarefa && criar("input", { type: "checkbox", checked: feito });
    if (marca) {
      marca.setAttribute("aria-label", `Concluir ${item.titulo}`);
      marca.onchange = () => this.#tentar("tarefa", () =>
        api(`itens/${item.id}`, { metodo: "PATCH", corpo: { concluido: marca.checked } }));
    }
    const detalhes = tarefa ? [item.quando && diaHora(item.quando)] : [item.fim && `até ${hora(item.fim)}`];
    detalhes.push(item.lembrar_em && !item.avisado && !feito && item.lembrar_em !== item.quando && `aviso ${tarefa ? diaHora(item.lembrar_em).toLowerCase() : `às ${hora(item.lembrar_em)}`}`, item.nota);
    const texto = criar("button", { className: "texto", title: "Editar" }, item.titulo,
      criar("small", { textContent: detalhes.filter(Boolean).join(", ") }));
    texto.onclick = () => this.#editar(item.tipo, item);
    const apagar = criar("button", { className: "apagar", textContent: "Apagar" });
    apagar.setAttribute("aria-label", `Apagar ${item.titulo}`);
    apagar.onclick = async () => {
      if (!await this.#tentar(item.tipo, () => api(`itens/${item.id}`, { metodo: "DELETE" }))) return;
      const aviso = this.cartao("apagado", item);
      $(`lista-${item.tipo}`).prepend(aviso);
    };
    return criar("li", { className: [feito && "feito", tarefa && atrasada(item) && "atrasada"].filter(Boolean).join(" ") },
      marca, !tarefa && criar("time", { textContent: comHora(item.quando) ? hora(item.quando) : "Dia todo" }), texto, apagar);
  }

  #desenhar() {
    const { tarefas, eventos } = this.dados;
    const abertas = tarefas.filter((t) => !t.concluido_em);
    $("n-tarefas").textContent = abertas.length || "";
    $("n-agenda").textContent = eventos.length || "";
    $("lista-tarefa").replaceChildren(tarefas.length ? criar("ul", {}, ...tarefas.map((t) => this.#linha(t)))
      : criar("p", { className: "discreto", textContent: "Nenhuma tarefa. Diga “Jarvis, anota: comprar pão”, ou escreva abaixo." }));

    const hoje = local(new Date());
    const dias = Map.groupBy(eventos, (e) => (e.quando.slice(0, 10) < hoje ? hoje : e.quando.slice(0, 10)));
    $("lista-evento").replaceChildren(...(eventos.length
      ? [...dias].flatMap(([d, lista]) => [criar("h3", { textContent: dia(d) }), criar("ul", {}, ...lista.map((e) => this.#linha(e)))])
      : [criar("p", { className: "discreto", textContent: "Nada marcado. Diga “Jarvis, marca dentista amanhã às nove”, ou escreva abaixo." })]));

    const deHoje = [
      ...(dias.get(hoje) ?? []).map((e) => [e, comHora(e.quando) ? hora(e.quando) : "Dia todo"]),
      ...abertas.filter((t) => t.quando && t.quando.slice(0, 10) <= hoje).map((t) => [t, atrasada(t) ? "Atrasada" : "Tarefa"]),
    ];
    $("hoje-vazio").hidden = deHoje.length > 0;
    $("lista-hoje").replaceChildren(...deHoje.map(([i, rotulo]) => {
      const botao = criar("button", { title: i.titulo }, criar("small", { textContent: rotulo }), i.titulo);
      botao.onclick = () => { this.abrir(i.tipo === "tarefa" ? "tarefas" : "agenda"); this.aoEscolher?.(); };
      return criar("li", { className: atrasada(i) && i.tipo === "tarefa" ? "atrasada" : "" }, botao);
    }));
  }

  /* lembretes */
  #mostrarPermissao() {
    $("permitir-avisos").hidden = !("Notification" in window) || Notification.permission !== "default";
  }

  lembrar(lista) {
    const caixa = $("lembrete");
    const [i] = lista;
    if (!i) {
      caixa.hidden = true;
      this.atual = null;
      return;
    }
    const chave = `${i.id} ${i.lembrar_em}`;
    if (!this.avisados.has(chave)) {
      this.avisados.add(chave);
      this.tocarAviso();
      if ("Notification" in window && Notification.permission === "granted" && !document.hasFocus()) {
        new Notification(i.titulo, { body: i.quando ? diaHora(i.quando) : "Lembrete do Jarvis", icon: "icone.svg" })
          .onclick = () => window.focus();
      }
    }
    if (this.atual === chave) return;
    this.atual = chave;
    $("lembrete-titulo").textContent = i.titulo;
    $("lembrete-quando").textContent = [i.quando ? diaHora(i.quando) : "Lembrete", i.nota].filter(Boolean).join(", ");
    $("lembrete-feito").hidden = i.tipo !== "tarefa";
    const responder = (acao) => async () => {
      if (await this.#tentar(i.tipo, acao)) this.lembrar(lista.slice(1));
    };
    $("lembrete-ok").onclick = responder(() => api(`itens/${i.id}/lembrete`, { metodo: "POST", corpo: {} }));
    $("lembrete-adiar").onclick = responder(() => api(`itens/${i.id}/lembrete`, { metodo: "POST", corpo: { adiar_minutos: 10 } }));
    $("lembrete-feito").onclick = responder(() => api(`itens/${i.id}`, { metodo: "PATCH", corpo: { concluido: true } }));
    caixa.hidden = false;
  }
}
