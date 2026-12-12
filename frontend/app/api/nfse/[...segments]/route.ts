import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { parseEnv } from "node:util";

export const runtime = "nodejs";

const CNPJ = /^[A-Z0-9]{12}[0-9]{2}$/;
const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const LOOPBACK = /^(?:localhost|127\.0\.0\.1)(?::[0-9]+)?$/i;
const NO_CACHE = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };

type Context = { params: Promise<{ segments: string[] }> };

function error(status: number, detail: string) {
  return Response.json({ detail }, { status, headers: NO_CACHE });
}

function upstreamPath(method: string, segments: string[]) {
  const [cnpj, resource, id, action] = segments;
  if (method === "GET" && segments.length === 1 && cnpj === "ready") return "/readyz";
  if (method === "GET" && segments.length === 1 && cnpj === "catalog") return "/api/v1/nfse/catalog";
  if (!CNPJ.test(cnpj)) return null;

  const base = `/api/v1/nfse/issuers/${cnpj}`;
  if (method === "PUT" && segments.length === 1) return base;
  if (method === "PUT" && segments.length === 2 && resource === "certificate") {
    return `${base}/certificate`;
  }
  if (method === "POST" && segments.length === 2 && resource === "programming-municipal-code") {
    return `${base}/programming-municipal-code`;
  }
  if (resource !== "invoices") return null;
  if (method === "POST" && segments.length === 2) return `${base}/invoices`;
  if (!id || !UUID.test(id)) return null;
  if (method === "GET" && segments.length === 3) return `${base}/invoices/${id}`;
  if (method === "GET" && segments.length === 4 && action === "xml") {
    return `${base}/invoices/${id}/xml`;
  }
  if (method === "POST" && segments.length === 4 && action === "reconcile") {
    return `${base}/invoices/${id}/reconcile`;
  }
  return null;
}

async function apiToken() {
  if (process.env.NFSE_API_TOKEN) return process.env.NFSE_API_TOKEN;
  try {
    return parseEnv(await readFile(resolve(process.cwd(), "..", ".env"), "utf8")).NFSE_API_TOKEN;
  } catch {
    return undefined;
  }
}

class PayloadTooLarge extends Error {}

async function readBody(request: Request, limit: number) {
  if (Number(request.headers.get("content-length")) > limit) throw new PayloadTooLarge();
  const reader = request.body?.getReader();
  if (!reader) return undefined;

  const data = new Uint8Array(limit);
  let offset = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) return data.buffer.slice(0, offset);
    if (offset + value.length > limit) {
      await reader.cancel();
      throw new PayloadTooLarge();
    }
    data.set(value, offset);
    offset += value.length;
  }
}

async function proxy(request: Request, { params }: Context) {
  const path = upstreamPath(request.method, (await params).segments);
  if (!path) return error(404, "Operação indisponível.");

  const host = request.headers.get("host") ?? "";
  if (!LOOPBACK.test(host)) return error(403, "Abra o aplicativo pelo endereço local.");
  if (request.method !== "GET" && request.headers.get("origin") !== new URL(request.url).origin) {
    return error(403, "Abra o formulário no próprio aplicativo.");
  }

  const headers = new Headers({ Accept: "application/json, application/xml" });
  if (path !== "/readyz" && path !== "/api/v1/nfse/catalog") {
    const token = await apiToken();
    if (!token) return error(503, "O token da API precisa ser configurado no servidor.");
    headers.set("Authorization", `Bearer ${token}`);
  }

  const contentType = request.headers.get("content-type");
  const upload = path.endsWith("/certificate");
  const reconcile = path.endsWith("/reconcile");
  const municipalLookup = path.endsWith("/programming-municipal-code");
  const hasBody = request.method !== "GET" && !reconcile;
  if (hasBody) {
    const expected = upload ? /^multipart\/form-data;/i : /^application\/json(?:;|$)/i;
    if (!contentType || !expected.test(contentType)) {
      return error(415, "Formato de envio inválido.");
    }
    headers.set("Content-Type", contentType);
  }

  const idempotencyKey = request.headers.get("idempotency-key");
  if (request.method === "POST" && path.endsWith("/invoices") && idempotencyKey) {
    headers.set("Idempotency-Key", idempotencyKey);
  }

  try {
    const body = hasBody ? await readBody(request, upload ? 1_056_768 : 16_384) : undefined;
    const origin = process.env.NFSE_API_BASE_URL || "http://127.0.0.1:8000";
    const upstream = await fetch(new URL(path, origin), {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(reconcile ? 160_000 : municipalLookup ? 85_000 : 12_000),
    });

    const responseHeaders = new Headers(NO_CACHE);
    for (const name of ["content-type", "content-disposition"]) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
  } catch (cause) {
    if (cause instanceof PayloadTooLarge) return error(413, "O arquivo ou formulário é muito grande.");
    return error(502, "Não foi possível acessar a API. Verifique se o serviço está em execução.");
  }
}

export const GET = proxy;
export const PUT = proxy;
export const POST = proxy;
