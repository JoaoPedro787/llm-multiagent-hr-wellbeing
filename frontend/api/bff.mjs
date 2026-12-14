// BFF Proxy da Frente 1 (Vercel) para o Backend Unificado (Frente 2).
// Preserva same-origin para cookies HttpOnly, CSRF, headers HTMX e uploads multipart.

export const config = {
  api: {
    bodyParser: false,
  },
};

const BLOQUEADOS = ["/_agentes", "/_protecao"];
const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "host",
  "content-length",
]);

function montarUrlDestino(req, backendBase) {
  const original = new URL(req.url, `https://${req.headers.host || "localhost"}`);
  const caminhoRewrite = original.searchParams.get("__caminho");
  original.searchParams.delete("__caminho");
  const caminho = caminhoRewrite || original.pathname || "/";
  const qs = original.searchParams.toString();
  return {
    caminho,
    destino: `${backendBase.replace(/\/+$/, "")}${caminho}${qs ? `?${qs}` : ""}`,
  };
}

function limparDomainSetCookie(valor) {
  return valor.replace(/;\s*Domain=[^;]+/gi, "");
}

async function lerCorpo(req) {
  if (req.method === "GET" || req.method === "HEAD") return undefined;
  const partes = [];
  for await (const chunk of req) {
    partes.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  return partes.length ? Buffer.concat(partes) : undefined;
}

export default async function handler(req, res) {
  const backendBase = process.env.BACKEND_URL;
  if (!backendBase) {
    res.status(500).json({ erro: "BACKEND_URL não configurada no Frontend." });
    return;
  }

  const { caminho, destino } = montarUrlDestino(req, backendBase);
  if (BLOQUEADOS.some((prefixo) => caminho === prefixo || caminho.startsWith(`${prefixo}/`))) {
    res.status(403).json({ erro: "rota interna restrita" });
    return;
  }

  const cabecalhos = new Headers();
  for (const [chave, valor] of Object.entries(req.headers)) {
    if (!valor || HOP_BY_HOP.has(chave.toLowerCase())) continue;
    cabecalhos.set(chave, Array.isArray(valor) ? valor.join(", ") : valor);
  }
  if (req.headers.host) cabecalhos.set("x-forwarded-host", req.headers.host);
  cabecalhos.set("x-forwarded-proto", req.headers["x-forwarded-proto"] || "https");

  const corpo = await lerCorpo(req);
  const resposta = await fetch(destino, {
    method: req.method,
    headers: cabecalhos,
    body: corpo,
    redirect: "manual",
  });

  res.status(resposta.status);

  const cookies = typeof resposta.headers.getSetCookie === "function" ? resposta.headers.getSetCookie() : [];
  if (cookies.length) {
    res.setHeader("Set-Cookie", cookies.map(limparDomainSetCookie));
  }

  resposta.headers.forEach((valor, chave) => {
    const k = chave.toLowerCase();
    if (HOP_BY_HOP.has(k) || k === "set-cookie" || k === "content-encoding") return;
    res.setHeader(chave, valor);
  });

  const buffer = Buffer.from(await resposta.arrayBuffer());
  res.send(buffer);
}
