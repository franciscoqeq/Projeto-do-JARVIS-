import { Agenda } from "./agenda.js";
import { AltoFalante } from "./alto-falante.js";
import { api } from "./api.js";
import { Central } from "./central.js";
import { Configuracoes, SELOS } from "./configuracoes.js";
import { pareceEco, temFala } from "./eco.js";
import { Esfera } from "./esfera.js";
import { Escuta, mensagemDeMicrofone } from "./escuta.js";
import { Onda } from "./onda.js";
import { Painel } from "./painel.js";

const $ = (id) => document.getElementById(id);
const SILENCIO_MAXIMO = 120_000; // sem fala por dois minutos, o microfone desliga
const MAX_RECONEXOES = 3;
const ESPERA_POR_SOM = 7000;
const SOM_MINIMO = 0.003;

const s = {
  modo: "texto",
  conversaId: null,
  resposta: null,        // { id, el, texto, gerando }
  esperandoInicio: false,
  mic: "desligado",      // desligado | ligando | ligado
  nivelMic: 0,
  picoMic: 0,
  reconexoes: 0,
  ultimaFala: 0,
};

const altoFalante = new AltoFalante(() => situar());
const escuta = new Escuta({
  parcial: aoFalar,
  final: aoTerminarFrase,
  nivel: (n) => { s.nivelMic = n; s.picoMic = Math.max(s.picoMic, n); vigiarSilencio(); },
  fim: aoCairEscuta,
});
const niveis = () => ({ voce: s.mic === "ligado" ? s.nivelMic : 0, assistente: altoFalante.nivel });
const onda = new Onda($("onda"), niveis);
new Esfera($("esfera"), () => ({ fase: faseAtual(), ...niveis() }));
const agenda = new Agenda({ tocarAviso: () => altoFalante.sino() });
agenda.aoEscolher = () => fecharHistorico();
const central = new Central({ tocarAviso: () => altoFalante.sino() });
const painel = new Painel((dados) => {
  agenda.lembrar(dados.lembretes);
  central.mostrar(dados.agentes, dados.pedidos);
});
central.aoMudar = () => painel.atualizar();
const config = new Configuracoes((motivo) => {
  mostrarFaixa();
  mostrarNucleo();
  if (motivo === "consentimento") desligarMicrofone();
  if (motivo === "microfone" && s.mic !== "desligado") { desligarMicrofone(); ligarMicrofone(); }
});

/* ---------- conexão com o servidor local ---------- */
let ws;
let abertura;

function conectar() {
  if (ws?.readyState === WebSocket.OPEN) return Promise.resolve();
  abertura ??= new Promise((ok, falhou) => {
    ws = new WebSocket(`ws://${location.host}/ao-vivo`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => { abertura = null; ok(); };
    ws.onmessage = ({ data }) => (typeof data === "string" ? receber(JSON.parse(data)) : receberAudio(data));
    ws.onclose = () => {
      abertura = null;
      falhou(new Error("O servidor local não está respondendo. Verifique se a janela do assistente continua aberta."));
      if (s.mic !== "desligado") desligarMicrofone();
      s.esperandoInicio = false;
      fecharResposta(true);
      situar();
    };
  });
  return abertura;
}

async function mandar(dados) {
  await conectar();
  ws.send(JSON.stringify(dados));
}

function receber(m) {
  const atual = s.resposta?.id === m.resposta_id ? s.resposta : null;
  switch (m.tipo) {
    case "inicio":
      s.esperandoInicio = false;
      altoFalante.parar();
      s.conversaId = m.conversa_id;
      $("titulo").textContent = m.titulo;
      s.resposta = { id: m.resposta_id, el: null, texto: "", gerando: true };
      listarConversas();
      break;
    case "texto":
      if (!atual) return;
      atual.texto += m.delta;
      atual.el ??= bolha("assistant", "");
      atual.el.querySelector("p").textContent = atual.texto;
      rolar();
      break;
    case "agentes":
      painel.atualizar();
      return;
    case "anuncio":
      anuncios.push(m);
      painel.atualizar();
      break;
    case "acao":
      $("vazio").hidden = true;
      $("mensagens").insertBefore(agenda.cartao(m.acao, m.item), parcial);
      rolar();
      agenda.atualizar();
      break;
    case "aviso":
      if (atual) avisar(m.mensagem, true);
      break;
    case "erro":
      s.esperandoInicio = false;
      if (!m.resposta_id || atual) avisar(m.mensagem, ["nao_configurado", "chave_invalida", "sem_creditos", "sem_login", "sem_claude_code"].includes(m.codigo));
      if (["sem_creditos", "sem_login", "limite_plano"].includes(m.codigo)) config.atualizar(); // o painel deixa de dizer "Conectado"
      break;
    case "fim":
      if (atual) atual.gerando = false;
      painel.atualizar();
      break;
    case "voz_pronta":
    case "erro_voz":
      esperaVoz?.(m);
      esperaVoz = null;
      break;
  }
  situar();
}

function receberAudio(quadro) {
  if (new DataView(quadro).getUint32(0, true) !== s.resposta?.id) return; // sobra de resposta cortada
  altoFalante.tocar(new Int16Array(quadro, 4));
  situar();
}

/* ---------- mensagens ---------- */
const respondendo = () => s.esperandoInicio || s.resposta?.gerando || altoFalante.tocando;

/** Avisos dos agentes esperam uma pausa: nunca cortam quem está falando. */
const anuncios = [];
function dizerProximoAnuncio() {
  if (!anuncios.length || respondendo() || parcial || s.mic === "ligando") return;
  if (s.modo === "voz" && performance.now() - s.ultimaFala < 1500) return;
  const { id } = anuncios.shift();
  s.esperandoInicio = true;
  situar();
  mandar({ tipo: "anunciar", id, falar: s.modo === "voz", conversa_id: s.conversaId, ms_ouvidos: fecharResposta(false) })
    .catch(() => { s.esperandoInicio = false; situar(); });
}
setInterval(dizerProximoAnuncio, 500);

/** Cala o assistente agora. Devolve quanto da resposta chegou a ser ouvido. */
function fecharResposta(cortada) {
  const ms = Math.round(altoFalante.msOuvidos);
  const r = s.resposta;
  if (cortada && r && (r.gerando || altoFalante.tocando) && r.el) notar(r.el, "interrompida");
  altoFalante.parar();
  s.resposta = null;
  return ms;
}

function interromper() {
  if (!respondendo()) return;
  const ms_ouvidos = fecharResposta(true);
  s.esperandoInicio = false;
  mandar({ tipo: "interromper", ms_ouvidos }).catch(() => {});
  situar();
}

async function enviar(texto, origem) {
  const ms_ouvidos = fecharResposta(true);
  bolha("user", texto);
  s.esperandoInicio = true;
  situar();
  try {
    await mandar({ tipo: "mensagem", texto, origem, conversa_id: s.conversaId, falar: s.modo === "voz", ms_ouvidos });
  } catch (erro) {
    s.esperandoInicio = false;
    avisar(erro.message);
    situar();
  }
}

function bolha(papel, texto) {
  $("vazio").hidden = true;
  const el = Object.assign(document.createElement("article"), { className: `mensagem ${papel}` });
  el.append(Object.assign(document.createElement("p"), { textContent: texto }));
  if (parcial && el !== parcial) $("mensagens").insertBefore(el, papel === "assistant" ? parcial : null);
  else $("mensagens").append(el);
  rolar();
  return el;
}

function notar(el, texto) {
  if (!el.querySelector("small")) el.append(Object.assign(document.createElement("small"), { textContent: texto }));
}

function avisar(texto, configuravel = false) {
  const el = bolha("assistant", texto);
  el.classList.add("falha");
  if (configuravel) {
    const botao = Object.assign(document.createElement("button"), { className: "botao", textContent: "Abrir Configurações de Voz" });
    botao.onclick = () => config.abrir();
    el.append(botao);
  }
}

function rolar() {
  const m = $("mensagens");
  if (m.scrollHeight - m.scrollTop - m.clientHeight < 240) m.scrollTop = m.scrollHeight;
}

/* ---------- voz ---------- */
let parcial = null;
let esperaVoz = null;

function mostrarParcial(texto) {
  if (!texto) {
    parcial?.remove();
    parcial = null;
    return;
  }
  if (!parcial) {
    parcial = bolha("user", "");
    parcial.classList.add("parcial");
    parcial.setAttribute("aria-hidden", "true");
  }
  parcial.querySelector("p").textContent = texto;
  rolar();
}

const eco = (texto) => altoFalante.tocando && pareceEco(texto, s.resposta?.texto ?? "");

function aoFalar(texto) {
  if (!temFala(texto) || eco(texto)) return;
  s.ultimaFala = performance.now();
  s.reconexoes = 0;
  interromper();
  mostrarParcial(texto);
}

function aoTerminarFrase(texto) {
  mostrarParcial("");
  if (!temFala(texto) || eco(texto)) return;
  s.ultimaFala = performance.now();
  enviar(texto.trim(), "voz");
}

async function pedirVoz() {
  const resposta = new Promise((ok) => { esperaVoz = ok; });
  await mandar({ tipo: "iniciar_voz" });
  const m = await resposta;
  if (m.tipo === "erro_voz") throw Object.assign(new Error(m.mensagem), { configuravel: true });
  if (!await escuta.conectar(m.url)) throw Object.assign(new Error(), { tratado: true });
}

async function ligarMicrofone() {
  if (s.mic !== "desligado") return;
  if (!config.preferencias.consentimento_em) return $("consentimento").showModal();
  s.mic = "ligando";
  s.reconexoes = 0;
  situar();
  try {
    await altoFalante.preparar();
    try {
      await escuta.abrirMicrofone();
    } catch (erro) {
      throw new Error(mensagemDeMicrofone(erro));
    }
    if (s.mic !== "ligando") return escuta.fechar(); // desistiu enquanto o navegador perguntava
    await pedirVoz();
    if (s.mic !== "ligando") return;
    s.mic = "ligado";
    s.ultimaFala = performance.now();
    s.picoMic = 0;
    setTimeout(conferirSom, ESPERA_POR_SOM);
  } catch (erro) {
    desligarMicrofone();
    if (!erro.tratado) avisar(erro.message, erro.configuravel);
  }
  situar();
}

function desligarMicrofone() {
  if (s.mic === "desligado") return;
  s.mic = "desligado";
  s.nivelMic = 0;
  escuta.fechar();
  mostrarParcial("");
  if (ws?.readyState === WebSocket.OPEN) mandar({ tipo: "encerrar_voz" }).catch(() => {});
  situar();
}

async function aoCairEscuta({ erro, reconectavel }) {
  mostrarParcial("");
  if (reconectavel && s.mic === "ligado" && s.reconexoes < MAX_RECONEXOES) {
    s.reconexoes++;
    s.mic = "ligando";
    situar();
    await new Promise((r) => setTimeout(r, 500 * 2 ** s.reconexoes));
    if (s.mic !== "ligando") return;
    try {
      await pedirVoz();
      if (s.mic === "ligando") s.mic = "ligado";
      return situar();
    } catch (falha) {
      if (falha.tratado) return; // a própria escuta já avisou
      erro = falha.message;
    }
  }
  if (s.mic === "desligado") return;
  desligarMicrofone();
  avisar(erro);
}

/** Microfone errado ou mudo no Windows entrega silêncio, sem erro nenhum. Melhor avisar. */
function conferirSom() {
  if (s.mic !== "ligado" || s.picoMic > SOM_MINIMO) return;
  avisar(`Não estou recebendo som de “${escuta.nomeDoMicrofone}”. Escolha outro microfone nas configurações ou veja se ele está no mudo.`, true);
}

function vigiarSilencio() {
  if (s.mic !== "ligado") return;
  if (respondendo()) s.ultimaFala = performance.now();
  else if (performance.now() - s.ultimaFala > SILENCIO_MAXIMO) {
    desligarMicrofone();
    avisar("Desliguei o microfone depois de dois minutos sem fala. Ligue de novo quando quiser continuar.");
  }
}

function mudarModo(modo) {
  s.modo = modo;
  if (modo === "texto") {
    desligarMicrofone();
    if (altoFalante.tocando) interromper();
  } else {
    altoFalante.preparar();
  }
  situar();
}

/* ---------- tela ---------- */
function faseAtual() {
  if (altoFalante.tocando) return "falando";
  if (respondendo()) return "pensando";
  return s.mic === "ligado" ? "ouvindo" : "espera";
}

const FASES = { espera: "Em espera", ouvindo: "Ouvindo", pensando: "Pensando", falando: "Falando" };
const BOTAO = {
  desligado: ["Falar com Jarvis", "Toque para ligar o microfone"],
  ligando: ["Conectando…", "Toque para cancelar"],
  ligado: ["Microfone ligado", "Toque para desligar"],
};

function situar() {
  const voz = s.modo === "voz";
  $("encerrar-voz").hidden = !voz;
  $("fase").textContent = FASES[faseAtual()];
  $("modo-voz").setAttribute("aria-pressed", voz);
  $("modo-texto").setAttribute("aria-pressed", !voz);
  $("parar").hidden = !respondendo();
  $("microfone").setAttribute("aria-pressed", s.mic === "ligado");
  [$("microfone-acao").textContent, $("microfone-dica").textContent] = BOTAO[s.mic];
  mostrarNucleo();
  $("situacao").textContent =
    s.mic === "ligando" ? "Conectando…"
    : altoFalante.tocando ? (s.mic === "ligado" ? "Falando. Comece a falar para interromper." : "Falando")
    : respondendo() ? "Pensando…"
    : s.mic === "ligado" ? `Ouvindo por ${escuta.nomeDoMicrofone}` : "Microfone desligado";
}

function item(id, classe, texto) {
  $(id).className = classe;
  $(id).querySelector("small").textContent = texto;
}

function mostrarNucleo() {
  const e = config.estado;
  const p = config.preferencias;
  if (!e || !p) return;
  const { claude, voz } = config.pronto;
  item("n-claude", claude ? "ok" : "falta", claude ? "Conectado" : SELOS[e.claude.estado] ?? "Com problema");
  item("n-eleven", voz ? "ok" : "falta", voz ? "Conectada" : SELOS[e.elevenlabs.estado] ?? "Com problema");
  item("n-voz", p.voice_id && p.resposta_falada ? "ok" : p.voice_id ? "" : "falta",
    !p.voice_id ? "Nenhuma escolhida" : p.resposta_falada ? p.voz_nome : `${p.voz_nome}, fala desativada`);
  item("n-mic", s.mic === "ligado" ? "vivo" : "", { desligado: "Desligado", ligando: "Conectando", ligado: "Ligado" }[s.mic]);
  const pronto = claude && voz && p.voice_id;
  $("selo-geral").className = `selo-geral ${pronto ? "ok" : "falta"}`;
  $("selo-geral").textContent = pronto ? "Tudo pronto" : claude ? "Pronto para texto" : "Falta conectar";
}

function mostrarFaixa() {
  const { claude, voz } = config.pronto;
  const e = config.estado;
  if (!e) return;
  let texto = "";
  if (!claude) texto = e.claude.mensagem;
  else if (!voz) texto = `${e.elevenlabs.mensagem} O chat em texto já funciona.`;
  else if (!config.preferencias.voice_id) texto = "Escolha uma voz para ouvir as respostas.";
  $("faixa").hidden = !texto;
  $("faixa-texto").textContent = texto;
  $("faixa-acao").textContent = "Configurar";
}

async function listarConversas() {
  const { conversas } = await api("conversas").catch(() => ({ conversas: [] }));
  $("historico-vazio").hidden = conversas.length > 0;
  $("lista-conversas").replaceChildren(...conversas.map((c) => {
    const li = Object.assign(document.createElement("li"), { className: c.id === s.conversaId ? "atual" : "" });
    const abrir = Object.assign(document.createElement("button"), { className: "abrir", textContent: c.titulo, title: c.titulo });
    abrir.onclick = () => abrirConversa(c.id);
    const apagar = Object.assign(document.createElement("button"), { className: "apagar", textContent: "Apagar" });
    apagar.setAttribute("aria-label", `Apagar conversa ${c.titulo}`);
    apagar.onclick = async () => {
      if (!apagar.classList.contains("confirmar")) {
        apagar.classList.add("confirmar");
        apagar.textContent = "Confirmar";
        apagar.onblur = () => { apagar.classList.remove("confirmar"); apagar.textContent = "Apagar"; };
        return;
      }
      if (c.id === s.conversaId) novaConversa();
      await api(`conversas/${c.id}`, { metodo: "DELETE" }).catch((erro) => avisar(erro.message));
      painel.atualizar();
      listarConversas();
    };
    li.append(abrir, apagar);
    return li;
  }));
}

function limparTela() {
  if (respondendo()) interromper();
  fecharResposta(false);
  mostrarParcial("");
  document.querySelectorAll("#mensagens > :is(.mensagem, .acao)").forEach((el) => el.remove());
  $("vazio").hidden = false;
  fecharHistorico();
}

function novaConversa() {
  limparTela();
  agenda.abrir("conversa");
  s.conversaId = null;
  $("titulo").textContent = "Nova conversa";
  listarConversas();
  $("entrada").focus();
}

async function abrirConversa(id) {
  limparTela();
  agenda.abrir("conversa");
  try {
    const c = await api(`conversas/${id}`);
    s.conversaId = id;
    $("titulo").textContent = c.titulo;
    for (const m of c.mensagens) {
      const el = bolha(m.papel, m.texto);
      if (m.interrompida) notar(el, "interrompida");
    }
    $("mensagens").scrollTop = $("mensagens").scrollHeight;
  } catch (erro) {
    avisar(erro.message);
  }
  listarConversas();
}

function fecharHistorico() {
  $("historico").classList.remove("aberto");
  $("abrir-historico").setAttribute("aria-expanded", "false");
}

$("abrir-historico").onclick = (e) => {
  e.stopPropagation();
  $("historico").classList.add("aberto");
  $("abrir-historico").setAttribute("aria-expanded", "true");
};
document.addEventListener("click", (e) => { if (!$("historico").contains(e.target)) fecharHistorico(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") fecharHistorico(); });
$("nova-conversa").onclick = novaConversa;
$("faixa-acao").onclick = () => config.abrir();
$("modo-texto").onclick = () => mudarModo("texto");
$("modo-voz").onclick = () => mudarModo("voz");
$("microfone").onclick = () => {
  if (s.mic !== "desligado") return desligarMicrofone();
  if (s.modo !== "voz") mudarModo("voz");
  ligarMicrofone();
};
$("c-nova").onclick = novaConversa;
$("c-dia").onclick = () => {
  agenda.abrir("conversa");
  enviar("Me ajude a planejar meu dia. Veja o que já tenho marcado e me pergunte o que falta.", "texto");
};
$("c-agentes").onclick = () => {
  agenda.abrir("conversa");
  enviar("Como estão meus agentes? Diga quem está trabalhando e o último resultado de cada um.", "texto");
};
$("c-foco").onclick = () => {
  const foco = document.body.classList.toggle("foco");
  $("c-foco").setAttribute("aria-pressed", foco);
  $("c-foco").querySelector("span").textContent = foco ? "Sair do modo foco" : "Modo foco";
};
$("encerrar-voz").onclick = () => mudarModo("texto");
$("parar").onclick = interromper;
$("recusar").onclick = () => $("consentimento").close();
$("aceitar").onclick = async () => {
  $("consentimento").close();
  try {
    await config.consentir();
    await ligarMicrofone();
  } catch (erro) {
    avisar(erro.message);
  }
};
$("formulario").onsubmit = (e) => {
  e.preventDefault();
  const texto = $("entrada").value.trim();
  if (!texto) return;
  $("entrada").value = "";
  ajustarAltura();
  agenda.abrir("conversa");
  enviar(texto, "texto");
};
$("entrada").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("formulario").requestSubmit();
  }
};
$("entrada").oninput = ajustarAltura;
function ajustarAltura() {
  const campo = $("entrada");
  campo.style.height = "auto";
  campo.style.height = `${campo.scrollHeight + 2}px`;
}

situar();
onda.iniciar();
painel.iniciar();
agenda.atualizar();
central.sincronizar().then(() => painel.atualizar());
setInterval(() => agenda.atualizar(), 60_000); // vira o dia e marca atrasos sozinho
listarConversas();
conectar().catch((erro) => avisar(erro.message));
config.iniciar().catch((erro) => avisar(erro.message));
