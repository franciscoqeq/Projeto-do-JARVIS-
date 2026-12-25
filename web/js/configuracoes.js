import { api } from "./api.js";
import { escolherMicrofone, microfoneEscolhido } from "./escuta.js";

const $ = (id) => document.getElementById(id);
export const SELOS = {
  conectado: "Conectado", nao_configurado: "Não conectado", chave_invalida: "Chave recusada",
  sem_permissao: "Falta permissão", sem_creditos: "Sem créditos", sem_conexao: "Sem conexão",
  sem_login: "Falta entrar", sem_claude_code: "Falta instalar", limite_plano: "Limite atingido",
};
const numero = new Intl.NumberFormat("pt-BR");
const decimal = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2 });

export class Configuracoes {
  constructor(aoMudar) {
    this.aoMudar = aoMudar;
    this.vozes = [];
    $("abrir-config").onclick = () => this.abrir();
    $("fechar-config").onclick = () => $("config").close();
    $("config").onclose = () => this.#pararTeste();
    $("verificar").onclick = () => this.atualizar();
    $("testar").onclick = () => this.#testar();
    $("escolha-mic").onchange = (e) => { escolherMicrofone(e.target.value); this.aoMudar("microfone"); };
    navigator.mediaDevices?.addEventListener?.("devicechange", () => this.listarMicrofones());
    $("resposta-falada").onchange = (e) => this.#salvar({ resposta_falada: e.target.checked });
    $("modelo").onchange = (e) => this.#salvar({ modelo: e.target.value });
    for (const opcao of document.querySelectorAll("[name=cerebro]")) {
      opcao.onchange = async () => { await this.#salvar({ cerebro: opcao.value }); await this.atualizar(); };
    }
    for (const id of ["velocidade", "estabilidade", "estilo"]) {
      $(id).oninput = () => this.#mostrarAjuste(id);
      $(id).onchange = (e) => this.#salvar({ [id]: Number(e.target.value) });
    }
    let espera;
    $("busca-voz").oninput = () => {
      clearTimeout(espera);
      espera = setTimeout(() => this.#desenharVozes(), 120);
    };
    $("autorizar").onclick = () => this.#escolherVoz(this.pendente, true);
    $("nao-autorizar").onclick = () => { $("autorizacao").hidden = true; this.#desenharVozes(); };
    $("revogar").onclick = async () => {
      await this.#tentar($("erro-voz"), async () => {
        this.preferencias = { ...this.preferencias, ...await api("consentimento", { metodo: "DELETE" }) };
      });
      this.#mostrarPreferencias();
      this.aoMudar("consentimento");
    };
    for (const form of document.querySelectorAll("form.chave")) {
      form.onsubmit = (e) => { e.preventDefault(); this.#conectar(form); };
      form.querySelector(".remover").onclick = () => this.#desconectar(form);
    }
  }

  async iniciar() {
    this.preferencias = await api("preferencias");
    $("modelo").replaceChildren(...Object.entries(this.preferencias.modelos).map(([id, nome]) => new Option(nome, id)));
    this.#mostrarPreferencias();
    await this.atualizar();
  }

  async listarMicrofones() {
    const todos = await navigator.mediaDevices?.enumerateDevices().catch(() => []) ?? [];
    // "default" e "communications" são atalhos do Windows para um dos microfones da lista.
    const mics = todos.filter((d) => d.kind === "audioinput" && d.label && !["default", "communications"].includes(d.deviceId));
    $("escolha-mic").replaceChildren(new Option("Padrão do Windows", ""), ...mics.map((d) => new Option(d.label, d.deviceId)));
    $("escolha-mic").value = mics.some((d) => d.deviceId === microfoneEscolhido()) ? microfoneEscolhido() : "";
    $("ajuda-mic").hidden = mics.length > 0;
  }

  abrir() {
    this.listarMicrofones();
    $("config").showModal();
    this.atualizar();
  }

  async consentir() {
    this.preferencias = { ...this.preferencias, ...await api("consentimento", { metodo: "POST" }) };
    this.#mostrarPreferencias();
  }

  async atualizar() {
    for (const s of ["elevenlabs", "claude"]) this.#selo(s, "Verificando", "");
    $("verificar").disabled = true;
    try {
      await this.#aplicarEstado(await api("estado"));
    } catch (erro) {
      for (const s of ["elevenlabs", "claude"]) this.#selo(s, "Sem resposta", "ruim");
      $("detalhe-elevenlabs").textContent = erro.message;
    } finally {
      $("verificar").disabled = false;
    }
  }

  async #aplicarEstado(estado) {
    this.estado = estado;
    const e = estado.elevenlabs;
    const c = estado.claude;
    for (const [nome, s] of [["elevenlabs", e], ["claude", c]]) {
      const ok = s.estado === "conectado";
      this.#selo(nome, SELOS[s.estado] ?? "Com problema", ok ? "ok" : s.estado === "nao_configurado" ? "" : "ruim");
      const form = document.querySelector(`form[data-servico=${nome}]`);
      const fixa = s.origem === "ambiente";
      const pelaApi = nome !== "claude" || c.modo === "api";
      form.hidden = fixa || !pelaApi;
      if (nome === "claude") $("ajuda-api").hidden = !pelaApi;
      form.querySelector(".remover").hidden = s.origem !== "cofre";
      form.querySelector("input").placeholder = s.final ? `Salva: …${s.final}` : "Cole a chave aqui";
      const partes = [s.mensagem ?? ""];
      if (fixa && pelaApi) partes.push("A chave vem de uma variável de ambiente.");
      if (nome === "claude" && ok) partes.push(c.plano ? `Plano ${c.plano}. Modelo: ${c.modelo}.` : `Modelo: ${c.modelo}.`);
      if (nome === "elevenlabs" && ok) {
        partes.push(e.plano ? `Plano ${e.plano}, ${numero.format(e.creditos_usados)} de ${numero.format(e.creditos_limite)} créditos usados no período.`
          : "A chave não tem permissão para mostrar o plano; o resto funciona.");
        if (e.servidor !== "https://api.elevenlabs.io") partes.push(`Servidor: ${e.servidor}.`);
      }
      $(`detalhe-${nome}`).textContent = partes.filter(Boolean).join(" ");
    }
    this.vozes = [];
    this.avisoVozes = "Conecte a conta ElevenLabs para ver as vozes.";
    if (e.estado === "conectado") {
      try {
        this.vozes = (await api("vozes")).vozes;
        this.avisoVozes = "Nenhuma voz na conta.";
      } catch (erro) {
        this.avisoVozes = erro.message;
      }
    }
    this.preferencias = await api("preferencias");
    this.#mostrarPreferencias();
    this.#desenharVozes();
    this.aoMudar("estado");
  }

  get pronto() {
    return { claude: this.estado?.claude.estado === "conectado", voz: this.estado?.elevenlabs.estado === "conectado" };
  }

  #selo(servico, texto, classe) {
    $(`selo-${servico}`).textContent = texto;
    $(`selo-${servico}`).className = `selo ${classe}`;
  }

  async #tentar(alvo, acao) {
    alvo.hidden = true;
    try {
      return await acao();
    } catch (erro) {
      alvo.textContent = erro.message;
      alvo.hidden = false;
      return undefined;
    }
  }

  async #conectar(form) {
    const campo = form.querySelector("input");
    const botao = form.querySelector(".principal");
    if (!campo.value.trim()) return campo.focus();
    botao.disabled = true;
    botao.textContent = "Verificando…";
    const estado = await this.#tentar(form.querySelector(".erro"), () =>
      api(`chaves/${form.dataset.servico}`, { metodo: "PUT", corpo: { chave: campo.value } }));
    botao.disabled = false;
    botao.textContent = "Conectar";
    if (estado) {
      campo.value = "";
      await this.#aplicarEstado(estado);
    }
  }

  async #desconectar(form) {
    const estado = await this.#tentar(form.querySelector(".erro"), () =>
      api(`chaves/${form.dataset.servico}`, { metodo: "DELETE" }));
    if (estado) await this.#aplicarEstado(estado);
  }

  async #salvar(mudanca) {
    const novas = await this.#tentar($("erro-voz"), () => api("preferencias", { metodo: "PUT", corpo: mudanca }));
    if (novas) this.preferencias = novas;
    this.#mostrarPreferencias();
    this.aoMudar("preferencias");
  }

  #mostrarAjuste(id) {
    const campo = $(id);
    campo.nextElementSibling.textContent = id === "velocidade" ? `${decimal.format(campo.value)}×` : `${Math.round(campo.value * 100)}%`;
  }

  #mostrarPreferencias() {
    const p = this.preferencias;
    $("resposta-falada").checked = p.resposta_falada;
    $("modelo").value = p.modelo;
    for (const opcao of document.querySelectorAll("[name=cerebro]")) opcao.checked = opcao.value === p.cerebro;
    for (const id of ["velocidade", "estabilidade", "estilo"]) {
      $(id).value = p[id];
      this.#mostrarAjuste(id);
    }
    $("revogar").hidden = !p.consentimento_em;
    $("texto-consentimento").textContent = p.consentimento_em
      ? `Microfone autorizado em ${new Date(p.consentimento_em * 1000).toLocaleDateString("pt-BR")}. O áudio não é gravado por este aplicativo.`
      : "O microfone ainda não foi autorizado. O pedido aparece quando você ligá-lo pela primeira vez.";
  }

  #desenharVozes() {
    const lista = $("lista-vozes");
    const busca = $("busca-voz").value.trim().toLowerCase();
    const achadas = this.vozes.filter((v) => [v.nome, v.descricao, ...v.rotulos].join(" ").toLowerCase().includes(busca));
    if (!achadas.length) {
      const p = Object.assign(document.createElement("p"), { className: "discreto" });
      p.textContent = this.vozes.length ? "Nenhuma voz com esse nome ou estilo." : this.avisoVozes;
      return lista.replaceChildren(p);
    }
    lista.replaceChildren(...achadas.map((v) => {
      const rotulo = document.createElement("label");
      const radio = Object.assign(document.createElement("input"), {
        type: "radio", name: "voz", value: v.voice_id, checked: v.voice_id === this.preferencias.voice_id });
      radio.onchange = () => this.#escolherVoz(v, false);
      const texto = document.createElement("span");
      const detalhe = [v.portugues && "português", ...v.rotulos, v.clonada && "voz clonada"].filter(Boolean).join(", ");
      texto.append(v.nome, Object.assign(document.createElement("small"), { textContent: detalhe }));
      rotulo.append(radio, texto);
      return rotulo;
    }));
  }

  async #escolherVoz(voz, autorizacao) {
    $("autorizacao").hidden = true;
    $("erro-voz").hidden = true;
    try {
      this.preferencias = await api("preferencias", { metodo: "PUT", corpo: { voice_id: voz.voice_id, autorizacao } });
      this.aoMudar("preferencias");
    } catch (erro) {
      if (erro.codigo === "confirmar_autorizacao") {
        this.pendente = voz;
        $("autorizacao-texto").textContent = erro.message;
        $("autorizacao").hidden = false;
        $("autorizar").focus();
        return;
      }
      $("erro-voz").textContent = erro.message;
      $("erro-voz").hidden = false;
    }
    this.#desenharVozes();
  }

  #pararTeste() {
    this.audio?.pause();
    this.audio = null;
    $("testar").textContent = "Testar voz";
  }

  async #testar() {
    if (this.audio) return this.#pararTeste();
    const botao = $("testar");
    botao.disabled = true;
    botao.textContent = "Gerando…";
    const mp3 = await this.#tentar($("erro-voz"), () => api("voz/testar", { metodo: "POST", corpo: {} }));
    botao.disabled = false;
    botao.textContent = "Testar voz";
    if (!mp3 || !$("config").open) return;
    const url = URL.createObjectURL(mp3);
    this.audio = new Audio(url);
    this.audio.onended = () => { URL.revokeObjectURL(url); this.#pararTeste(); };
    botao.textContent = "Parar teste";
    try {
      await this.audio.play();
    } catch (erro) {
      if (erro.name === "AbortError") return; // o usuário parou o teste
      this.#pararTeste();
      $("erro-voz").textContent = "O navegador não conseguiu tocar a amostra. Tente de novo.";
      $("erro-voz").hidden = false;
    }
  }
}
