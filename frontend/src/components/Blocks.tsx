"use client";
import { useState } from "react";
import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { SEVERITY, QUALIF, dateFr, api, apiFile } from "@/lib/api";

const DOC_KIND: Record<string, string> = { mandat_public: "mandat électif", lobbying: "représentant d'intérêts" };

export function SourceRefs({ ids, invId }: { ids?: string[]; invId: string }) {
  if (!ids?.length) return null;
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
      {ids.slice(0, 6).map((id, i) => (
        <Link key={id} href={`/investigations/${invId}?tab=sources#${id}`} title="Voir la source"
          className="rounded bg-teal-50 px-1 text-[10px] font-medium text-teal-700 hover:bg-teal-100">
          src{ids.length > 1 ? i + 1 : ""}
        </Link>
      ))}
    </span>
  );
}

/** Textes à vérifier (Légifrance, H2A). L'objet et la date de la version s'affichent au survol. */
export function LegalRefs({ refs }: { refs?: any[] }) {
  if (!refs?.length) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1 text-xs text-slate-500">
      <span>Textes :</span>
      {refs.map((t) => (
        <a key={t.texte + t.ref} href={t.url} target="_blank" rel="noreferrer"
          title={`${t.texte}, ${t.ref} : ${t.objet}${t.version ? ` (version du ${dateFr(t.version)})` : ""}`}
          className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700 hover:border-teal-600 hover:text-teal-700">
          {t.ref}{t.texte === "Code de commerce" || t.ref.startsWith("NEP") ? "" : ` ${t.texte}`}
        </a>
      ))}
    </div>
  );
}

export function RedFlagCard({ f, invId }: { f: any; invId: string }) {
  const sev = SEVERITY[f.severity] || SEVERITY.info;
  return (
    <div className="card border-l-4 p-4" style={{ borderLeftColor: { critical: "#7f1d1d", high: "#dc2626", medium: "#f59e0b", low: "#2563eb", info: "#64748b" }[f.severity as string] }}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={`badge ${sev.cls}`}>{sev.label}</span>
        <span className="font-medium">{f.title}</span>
        <span className="text-xs text-slate-500">confiance {Math.round(f.confidence * 100)} % · {f.category}</span>
        <SourceRefs ids={f.source_ids} invId={invId} />
      </div>
      <p className="mt-1 text-sm text-slate-700">{f.description}</p>
      {f.a_verifier && <p className="mt-1 text-sm text-slate-600"><span className="font-medium">À vérifier :</span> {f.a_verifier}</p>}
      <LegalRefs refs={f.textes} />
      {f.entity_label && f.entity_id && (
        <Link href={`/investigations/${invId}/entities/${f.entity_id}`} className="mt-1 inline-block text-xs text-teal-700 hover:underline">
          Entité : {f.entity_label}
        </Link>
      )}
      {f.evidence?.length > 0 && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-slate-500">Justificatifs ({f.evidence.length})</summary>
          <ul className="mt-1 space-y-1">
            {f.evidence.map((ev: any, i: number) => (
              <li key={i} className="rounded bg-slate-50 p-2 font-mono text-[11px] text-slate-700">
                {Object.entries(ev).map(([k, v]) => (
                  <div key={k}>
                    <span className="text-slate-400">{k} :</span>{" "}
                    {typeof v === "string" && v.startsWith("http") ? (
                      <a className="text-teal-700 underline" href={v} target="_blank" rel="noreferrer">{v}</a>
                    ) : k === "dossier" || k === "dossier_lie" ? (
                      <Link className="text-teal-700 underline" href={`/investigations/${v}`}>ouvrir l'autre dossier</Link>
                    ) : typeof v === "object" ? JSON.stringify(v) : String(v)}
                  </div>
                ))}
              </li>
            ))}
          </ul>
          {f.rule && <p className="mt-1 text-slate-500">Règle : {f.rule}</p>}
        </details>
      )}
    </div>
  );
}

const CAT_COLORS: Record<string, string> = {
  bodacc_collective: "bg-red-600", bodacc_radiation: "bg-slate-700", bodacc_modification: "bg-amber-500",
  bodacc_dpc: "bg-teal-600", bodacc_creation: "bg-blue-600", bodacc_immatriculation: "bg-blue-600",
  creation: "bg-blue-600", fermeture: "bg-slate-700", bodacc_vente: "bg-violet-600", etablissement: "bg-cyan-600",
};

export function Timeline({ events, invId, showEntity = true }: { events: any[]; invId: string; showEntity?: boolean }) {
  if (!events.length) return <p className="text-sm text-slate-500">Aucun événement daté.</p>;
  return (
    <ol className="relative ml-3 border-l border-slate-200">
      {events.map((e) => (
        <li key={e.id} className="mb-4 ml-5">
          <span className={`absolute -left-[5px] mt-1.5 h-2.5 w-2.5 rounded-full ${CAT_COLORS[e.category] || "bg-slate-400"}`} />
          <div className="text-xs font-medium tabular-nums text-slate-500">{dateFr(e.date)}</div>
          <div className="text-sm font-medium">
            {e.title}
            {e.url && <a href={e.url} target="_blank" rel="noreferrer" className="ml-1 inline-block text-teal-700"><ExternalLink className="inline h-3 w-3" /></a>}
            <SourceRefs ids={e.source_id ? [e.source_id] : []} invId={invId} />
          </div>
          {e.description && <div className="text-sm text-slate-600">{e.description}</div>}
          {showEntity && e.entity_label && e.entity_id && (
            <Link href={`/investigations/${invId}/entities/${e.entity_id}`} className="text-xs text-slate-400 hover:underline">{e.entity_label}</Link>
          )}
        </li>
      ))}
    </ol>
  );
}

const INPI_API = "https://registre-national-entreprises.inpi.fr/api/";

function ReadButton({ d, invId, onChange }: { d: any; invId: string; onChange?: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const l = d.data?.lecture;
  if (l?.en_cours) return <span className="text-xs text-slate-500">Lecture en cours…</span>;
  return (
    <span className="text-xs">
      {l && !l.erreur && (
        <span className="mr-2 text-slate-500">
          Lu : {l.pages_ocr ? `${l.pages_ocr} page(s) par OCR, ` : ""}{l.operations} mention(s), {l.a_verifier} à vérifier
        </span>
      )}
      {l?.erreur && <span className="mr-2 text-red-600">Lecture impossible</span>}
      <button className="font-medium text-blue-700 hover:underline" title="Lire le document (texte ou OCR) ; résultat dans l'onglet Actes"
        onClick={async () => {
          setErr(null);
          try { await api(`/api/investigations/${invId}/documents/${d.id}/read`, { method: "POST" }); onChange?.(); }
          catch (e: any) { setErr(e.message); }
        }}>
        {l ? "Relire" : "Lire"}
      </button>
      {err && <span className="ml-2 text-red-600">{err}</span>}
    </span>
  );
}

export function DocumentsTable({ docs, invId, onChange }: { docs: any[]; invId: string; onChange?: () => void }) {
  if (!docs.length) return <p className="text-sm text-slate-500">Aucun document.</p>;
  return (
    <div className="card overflow-x-auto">
      <table className="w-full">
        <thead><tr><th className="th">Date</th><th className="th">Type</th><th className="th">Document</th><th className="th">Qualification</th><th className="th">Homonymie</th></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td className="td whitespace-nowrap tabular-nums">{dateFr(d.date)}</td>
              <td className="td"><span className="badge bg-slate-100 text-slate-700">{DOC_KIND[d.kind] || d.kind}</span></td>
              <td className="td">
                {d.url ? (
                  <a href={d.url.startsWith(INPI_API) ? apiFile(`/api/investigations/${invId}/documents/${d.id}/pdf`) : d.url}
                    target="_blank" rel="noreferrer" className="font-medium hover:underline">{d.title}</a>
                ) : d.title}
                {d.url?.startsWith(INPI_API) && <div><ReadButton d={d} invId={invId} onChange={onChange} /></div>}
                <div className="text-xs text-slate-500">{d.publisher}{d.entity_label ? ` · ${d.entity_label}` : ""}</div>
                {d.excerpt && <div className="mt-1 line-clamp-2 text-xs text-slate-600">{d.excerpt}</div>}
                <SourceRefs ids={d.source_id ? [d.source_id] : []} invId={invId} />
              </td>
              <td className="td text-xs">
                <span className={`badge ${d.qualification === "mention_mediatique" ? "bg-amber-50 text-amber-800" : d.qualification?.includes("condamnation") || ["procedure_collective", "sanction_administrative", "gel_avoirs", "sanction_ue", "sanction_h2a"].includes(d.qualification) ? "bg-red-50 text-red-700" : "bg-slate-50 text-slate-600"}`}>
                  {QUALIF[d.qualification] || d.qualification || "—"}
                </span>
              </td>
              <td className="td text-xs">
                <span className={`badge ${d.homonym_risk === "eleve" ? "bg-red-50 text-red-700" : d.homonym_risk === "moyen" ? "bg-amber-50 text-amber-800" : "bg-emerald-50 text-emerald-700"}`}>
                  {d.homonym_risk === "eleve" ? "élevé" : d.homonym_risk || "—"}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function KV({ rows }: { rows: [string, any][] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
      {rows.filter(([, v]) => v !== undefined).map(([k, v]) => (
        <div key={k} className="flex gap-3 border-b border-slate-100 pb-2">
          <dt className="w-44 shrink-0 text-slate-500">{k}</dt>
          <dd className="min-w-0 break-words">{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}
