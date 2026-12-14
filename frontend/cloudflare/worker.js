// Cloudflare Worker (Frente 1): entrega /static/* via Assets e encaminha SSR/HTMX ao Backend.

const BLOQUEADOS = ["/_agentes", "/_protecao"];

function limparDomainSetCookie(valor) {
  return valor.replace(/;\s*Domain=[^;]+/gi, "");
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (BLOQUEADOS.some((p) => url.pathname === p || url.pathname.startsWith(`${p}/`))) {
      return new Response(JSON.stringify({ erro: "rota interna restrita" }), {
        status: 403,
        headers: { "content-type": "application/json" },
      });
    }

    if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/formulario-estresse/static/")) {
      const asset = await env.ASSETS.fetch(request);
      if (asset.status !== 404) return asset;
    }

    const backendBase = (env.BACKEND_URL || "").replace(/\/+$/, "");
    if (!backendBase) {
      return new Response(JSON.stringify({ erro: "BACKEND_URL não configurada no Worker." }), {
        status: 500,
        headers: { "content-type": "application/json" },
      });
    }

    const destino = `${backendBase}${url.pathname}${url.search}`;
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.set("x-forwarded-host", url.host);
    headers.set("x-forwarded-proto", url.protocol.replace(":", ""));

    const init = {
      method: request.method,
      headers,
      redirect: "manual",
    };
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = request.body;
    }

    const resp = await fetch(destino, init);
    const novosHeaders = new Headers(resp.headers);
    novosHeaders.delete("set-cookie");
    const cookies = typeof resp.headers.getSetCookie === "function" ? resp.headers.getSetCookie() : [];
    for (const c of cookies) {
      novosHeaders.append("set-cookie", limparDomainSetCookie(c));
    }

    return new Response(resp.body, {
      status: resp.status,
      statusText: resp.statusText,
      headers: novosHeaders,
    });
  },
};
