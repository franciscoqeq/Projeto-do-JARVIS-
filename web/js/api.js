export class ErroApi extends Error {
  constructor({ codigo, mensagem }) {
    super(mensagem);
    this.codigo = codigo;
  }
}

export async function api(caminho, { metodo = "GET", corpo } = {}) {
  let r;
  try {
    r = await fetch(`/api/${caminho}`, {
      method: metodo,
      headers: corpo ? { "Content-Type": "application/json" } : {},
      body: corpo && JSON.stringify(corpo),
    });
  } catch {
    throw new ErroApi({ codigo: "offline", mensagem: "O servidor local não está respondendo. Verifique se a janela do assistente continua aberta." });
  }
  const json = r.headers.get("content-type")?.includes("application/json");
  if (!r.ok) throw new ErroApi(json ? await r.json() : { codigo: "interno", mensagem: "O servidor local teve um erro. Tente de novo." });
  if (r.status === 204) return null;
  return json ? r.json() : r.blob();
}
