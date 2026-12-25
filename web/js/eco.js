// O cancelamento de eco do navegador não é perfeito. Se a transcrição for só um
// trecho do que o assistente está dizendo, é a própria voz dele voltando.
const normalizar = (t) =>
  t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

export const temFala = (texto) => /[\p{L}\p{N}]/u.test(texto ?? "");

export function pareceEco(transcrito, falado) {
  const t = normalizar(transcrito);
  // Com uma ou duas palavras ("para", "espera") é mais seguro obedecer ao usuário.
  return t.split(" ").length >= 3 && ` ${normalizar(falado)} `.includes(` ${t} `);
}
