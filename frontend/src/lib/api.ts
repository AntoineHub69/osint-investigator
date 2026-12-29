import { isFresh, markAwake, wakeApi } from "./wake";

// Par défaut, même origine : les appels /api/* passent par le proxy Next.js (src/app/api/[...path]/route.ts),
// configuré à l'exécution par API_URL. NEXT_PUBLIC_API_URL permet d'appeler l'API directement si besoin.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");

function apiKey(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("osint_api_key");
}

const wake = () => wakeApi(`${API_URL}/api/health`);

/** Vrai si la réponse vient de l'API, faux si le proxy n'a pas pu la joindre (API en veille). */
async function reached(res: Response): Promise<boolean> {
  if (res.status !== 502) return true;
  const body = await res.clone().json().catch(() => null);
  return body?.code !== "api_unreachable";
}

async function request(path: string, init: RequestInit): Promise<Response> {
  const isGet = !init.method || init.method.toUpperCase() === "GET";
  if (!isFresh()) {
    // Une écriture n'est jamais rejouée (risque de doublon) : on s'assure d'abord que l'API est éveillée.
    if (!isGet && !(await wake())) throw new Error("Le serveur ne répond pas : l'action n'a pas été envoyée. Réessayez dans quelques minutes.");
    if (isGet) void wake();
  }
  let res = await fetch(`${API_URL}${path}`, init);
  let ok = await reached(res);
  if (!ok && isGet && (await wake())) {
    res = await fetch(`${API_URL}${path}`, init);
    ok = await reached(res);
  }
  if (ok) markAwake();
  return res;
}

/** Requête à l'API ; une réponse en erreur devient une exception portant le message destiné à l'utilisateur. */
async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = { "Content-Type": "application/json", ...(init.headers as any) };
  const key = apiKey();
  if (key) headers["X-API-Key"] = key;
  const res = await request(path, { ...init, headers, cache: "no-store" });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (res.status === 401 && body.code === "auth_required" && typeof window !== "undefined" && !window.location.pathname.startsWith("/connexion")) {
        window.location.href = `/connexion?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
      }
      detail = typeof body.detail === "string" ? body.detail
        : Array.isArray(body.detail) ? "Saisie invalide : vérifiez les champs du formulaire."
        : "Erreur inattendue du serveur. Réessayez dans un instant.";
    } catch {}
    throw new Error(detail || `Erreur ${res.status}`);
  }
  return res;
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await send(path, init);
  return res.status === 204 ? (undefined as T) : res.json();
}

/** Télécharge un fichier préparé par l'API. Un refus (mémoire occupée…) s'affiche dans la page, pas dans un onglet vide. */
export async function downloadFile(path: string): Promise<void> {
  const res = await send(path);
  const name = res.headers.get("content-disposition")?.match(/filename="?([^";]+)/)?.[1] || path.split("/").pop()!;
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export const fetcher = (path: string) => api(path);

export function withKey(url: string): string {
  const key = apiKey();
  return key ? `${url}${url.includes("?") ? "&" : "?"}api_key=${encodeURIComponent(key)}` : url;
}

/** Lien vers un fichier servi par l'API (PDF…), fragment « #page=N » conservé. */
export function apiFile(path: string): string {
  const [base, frag] = path.split("#");
  return withKey(`${API_URL}${base}`) + (frag ? `#${frag}` : "");
}

export const eur = (v: number | null | undefined, compact = false) =>
  v === null || v === undefined
    ? "n.c."
    : new Intl.NumberFormat("fr-FR", {
        style: "currency",
        currency: "EUR",
        maximumFractionDigits: compact ? 1 : 0,
        notation: compact ? "compact" : "standard",
      }).format(v);

export const pct = (v: number | null | undefined) =>
  v === null || v === undefined ? "n.c." : `${v.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`;

export const dateFr = (v: string | null | undefined) => {
  if (!v) return "—";
  const d = new Date(v);
  return isNaN(d.getTime()) ? v : d.toLocaleDateString("fr-FR");
};

export const SEVERITY: Record<string, { label: string; cls: string; rank: number }> = {
  critical: { label: "Critique", cls: "bg-red-900 text-white", rank: 4 },
  high: { label: "Élevé", cls: "bg-red-600 text-white", rank: 3 },
  medium: { label: "Modéré", cls: "bg-amber-500 text-white", rank: 2 },
  low: { label: "Faible", cls: "bg-blue-600 text-white", rank: 1 },
  info: { label: "Info", cls: "bg-slate-500 text-white", rank: 0 },
};

export const QUALIF: Record<string, string> = {
  condamnation_definitive: "Condamnation définitive",
  decision_definitive: "Décision définitive",
  procedure_en_cours: "Procédure en cours",
  decision_publiee: "Décision publiée",
  mention_mediatique: "Mention médiatique",
  information: "Information",
  procedure_collective: "Procédure collective",
  sanction_administrative: "Sanction AMF",
  transaction_homologuee: "Transaction AMF",
  gel_avoirs: "Gel des avoirs",
  sanction_ue: "Sanction UE",
  fuite_offshore: "Offshore Leaks",
  sanction_h2a: "Sanction H2A",
  decision_h2a_sans_sanction: "Décision H2A sans sanction",
};

export const REL_LABEL: Record<string, string> = {
  dirigeant: "Dirigeant",
  dirigeant_pm: "Dirigeant personne morale",
  ancien_dirigeant: "Ancien dirigeant",
  participation: "Filiale ou participation (comptes déposés)",
  adresse_partagee: "Adresse partagée",
  domiciliation: "Même adresse de siège",
  commissaire_aux_comptes: "Commissaire aux comptes",
  actionnaire: "Associé ou actionnaire",
  ancien_actionnaire: "Ancien associé",
  mandat_declare: "Mandat déclaré dans les comptes",
  cite_acte: "Société citée dans un acte",
  beneficiaire_effectif: "Bénéficiaire effectif",
};
