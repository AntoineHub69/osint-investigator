/**
 * Proxy côté serveur vers l'API FastAPI.
 * Le navigateur appelle la même origine (/api/...), ce qui évite CORS et permet de
 * configurer l'URL de l'API à l'exécution (variable API_URL) plutôt qu'à la compilation.
 * Si API_KEY est définie côté serveur web, elle est ajoutée ici : elle n'est jamais exposée au navigateur.
 */
import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";
export const maxDuration = 120;

const HOP_BY_HOP = ["host", "connection", "content-length", "accept-encoding", "transfer-encoding", "keep-alive", "upgrade"];

/** Le code api_unreachable indique au navigateur d'attendre le réveil de l'API (src/lib/wake.ts). */
function unreachable(method: string, target: string, reason: string) {
  console.error(`API injoignable : ${method} ${target.split("?")[0]} : ${reason}`);
  const detail = method === "GET"
    ? "Le serveur ne répond pas encore : il se réveille ou il est surchargé. Réessayez dans une minute."
    : "Le serveur n'a pas répondu à temps. Vérifiez si l'action a été prise en compte avant de la relancer.";
  return Response.json({ detail, code: "api_unreachable" }, { status: 502 });
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const base = (process.env.API_URL || "http://localhost:8000").replace(/\/$/, "");
  const { path } = await ctx.params;
  const target = `${base}/api/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  req.headers.forEach((v, k) => {
    if (!HOP_BY_HOP.includes(k.toLowerCase())) headers.set(k, v);
  });
  if (process.env.API_KEY && !headers.has("x-api-key")) headers.set("x-api-key", process.env.API_KEY);
  // IP réelle du visiteur pour la limitation de débit : dernière entrée ajoutée par l'hébergeur.
  headers.delete("x-osint-client-ip");
  // Marque les appels venant de l'interface : l'API exige alors une session utilisateur (si des comptes existent)
  headers.set("x-osint-proxy", "1");
  const xff = req.headers.get("x-forwarded-for");
  const ip = xff ? xff.split(",").pop()!.trim() : req.headers.get("x-real-ip") || "";
  if (ip) headers.set("x-osint-client-ip", ip);
  headers.delete("x-forwarded-for");
  // Délai maximal : une requête bloquée ne doit jamais figer l'interface (le suivi relance toutes les 2,5 s)
  const p = path.join("/");
  const timeoutMs = req.method === "GET" && !p.endsWith(".pdf") && !p.endsWith("/pdf") ? 25_000 : 110_000;
  const init: RequestInit = { method: req.method, headers, redirect: "manual", signal: AbortSignal.timeout(timeoutMs) };
  if (!["GET", "HEAD"].includes(req.method)) init.body = await req.arrayBuffer();
  try {
    const res = await fetch(target, init);
    // 502/503/504 sans JSON : réponse de l'hébergeur (service en veille ou en redémarrage), pas de l'API
    if ([502, 503, 504].includes(res.status) && !res.headers.get("content-type")?.includes("json")) {
      await res.body?.cancel();
      return unreachable(req.method, target, `HTTP ${res.status}`);
    }
    const out = new Headers();
    res.headers.forEach((v, k) => {
      if (!["content-encoding", "content-length", "transfer-encoding", "connection"].includes(k.toLowerCase())) out.set(k, v);
    });
    return new Response(res.status === 204 ? null : res.body, { status: res.status, headers: out });
  } catch (e: any) {
    return unreachable(req.method, target, e?.message || String(e));
  }
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
