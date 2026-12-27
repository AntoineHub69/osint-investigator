"use client";
import { AlertTriangle, CheckCircle2, ExternalLink, Hand, Info, KeyRound, MinusCircle, XCircle } from "lucide-react";
import { dateFr, QUALIF } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";

/** Bilan du criblage des sanctions, source par source.
 *  Règle : un résultat vide n'est jamais présenté comme un casier vierge ; chaque source dit ce qu'elle ne couvre pas. */
const STATUT: Record<string, { label: string; cls: string; Icon: any }> = {
  ok: { label: "Interrogée", cls: "text-emerald-700", Icon: CheckCircle2 },
  partiel: { label: "Interrogée en partie", cls: "text-amber-700", Icon: AlertTriangle },
  copie: { label: "Source indisponible : copie antérieure utilisée", cls: "text-amber-700", Icon: AlertTriangle },
  inaccessible: { label: "Inaccessible : rien n'a été vérifié", cls: "text-red-700", Icon: XCircle },
  manuel: { label: "Non automatisée : à consulter vous-même", cls: "text-amber-700", Icon: Hand },
  non_configure: { label: "Non configurée (identifiants manquants)", cls: "text-slate-600", Icon: KeyRound },
  non_applicable: { label: "Sans objet pour une personne physique", cls: "text-slate-500", Icon: MinusCircle },
  desactive: { label: "Désactivée pour cette investigation", cls: "text-slate-500", Icon: MinusCircle },
  en_attente: { label: "Non interrogée", cls: "text-slate-500", Icon: MinusCircle },
  voir_onglet: { label: "Voir l'onglet Auditeurs (H2A)", cls: "text-slate-600", Icon: Info },
};

export default function SanctionsPanel({ data, h2a, docs, invId }: { data: any; h2a: any; docs?: any[]; invId: string }) {
  if (!data)
    return (
      <div className="card p-5 text-sm text-slate-500">
        Bilan des sanctions non disponible pour cette investigation (antérieure à cette fonction) : relancez l'investigation pour l'obtenir.
      </div>
    );
  const hits = (docs || []).filter((d) => d.kind === "sanction" && !String(d.qualification || "").includes("h2a"));
  const sources = (data.sources || []).map((s: any) =>
    s.id === "h2a" && h2a ? { ...s, statut: h2a.statut === "ok" ? "ok" : "inaccessible", correspondances: (h2a.correspondances || []).length,
      total: h2a.decisions_total } : s);
  return (
    <div className="space-y-6">
      <section className="card border-amber-200 bg-amber-50/50 p-5">
        <div className="flex gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
          <div className="space-y-2 text-sm">
            <p className="font-medium">Ce qu'un résultat vide ne prouve pas</p>
            <p className="text-slate-700">{data.avertissement}</p>
            <p className="text-slate-600">
              {data.entites_criblees} noms criblés ({data.societes} sociétés, {data.personnes} personnes du dossier),{" "}
              <b>{data.correspondances} correspondance(s)</b> dans les listes interrogées automatiquement.
            </p>
          </div>
        </div>
      </section>

      <section className="space-y-3">
        <h3 className="text-base font-semibold">Sources, une par une</h3>
        <div className="grid gap-3 md:grid-cols-2">
          {sources.map((s: any) => {
            const st = STATUT[s.statut] || { label: s.statut, cls: "text-slate-600", Icon: Info };
            const checked = ["ok", "partiel", "copie"].includes(s.statut);
            return (
              <div key={s.id} className={`card p-4 ${checked && s.correspondances ? "border-red-200" : ""}`}>
                <div className="flex items-start justify-between gap-2">
                  <a href={s.lien} target="_blank" rel="noreferrer" className="text-sm font-medium hover:underline">
                    {s.nom} <ExternalLink className="inline h-3 w-3 text-slate-400" />
                  </a>
                  {checked && (
                    <span className={`badge shrink-0 ${s.correspondances ? "bg-red-50 text-red-700" : "bg-slate-100 text-slate-700"}`}>
                      {s.correspondances ? `${s.correspondances} correspondance(s)` : "Aucune correspondance"}
                    </span>
                  )}
                </div>
                <div className={`mt-1 flex items-center gap-1 text-xs ${st.cls}`}>
                  <st.Icon className="h-3.5 w-3.5" /> {st.label}
                  {s.total ? <span className="text-slate-500"> · {s.total.toLocaleString("fr-FR")} fiches ou décisions examinées</span> : null}
                  {s.mise_a_jour ? <span className="text-slate-500"> · liste du {dateFr(s.mise_a_jour.slice(0, 10))}</span> : null}
                  {s.source_ids?.length ? <SourceRefs ids={s.source_ids} invId={invId} /> : null}
                </div>
                {s.erreur && <p className="mt-2 text-xs text-red-700">{s.erreur}</p>}
                <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-700">
                  {(s.couvre || []).map((c: string) => <li key={c}>{c}</li>)}
                </ul>
                <div className="mt-2 text-xs font-medium text-red-800">Ne couvre pas</div>
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-slate-600">
                  {(s.ne_couvre_pas || []).map((c: string) => <li key={c}>{c}</li>)}
                </ul>
                {s.statut === "non_configure" && s.activation && (
                  <p className="mt-2 rounded bg-slate-50 p-2 text-xs text-slate-600"><b>Pour l'activer :</b> {s.activation}</p>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {hits.length > 0 && (
        <section className="space-y-3">
          <h3 className="text-base font-semibold">Correspondances à vérifier</h3>
          {hits.map((d) => (
            <div key={d.id} className={`card p-4 ${d.homonym_risk === "faible" ? "border-red-200" : ""}`}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <a href={d.url} target="_blank" rel="noreferrer" className="text-sm font-medium hover:underline">
                    {d.title} <ExternalLink className="inline h-3 w-3 text-slate-400" />
                  </a>
                  <div className="text-xs text-slate-500">
                    {d.publisher}{d.date ? ` · ${dateFr(d.date)}` : ""} · rattaché à <b>{d.entity_label}</b>
                  </div>
                </div>
                <span className="badge shrink-0 bg-red-50 text-red-700">{QUALIF[d.qualification] || d.qualification}</span>
              </div>
              {d.excerpt && <div className="mt-2 text-sm text-slate-700">{d.excerpt}</div>}
              <div className="mt-2 text-xs text-slate-500">
                Homonymie {d.homonym_risk}
                {d.homonym_risk === "faible" ? " : date de naissance ou dénomination exacte concordante."
                  : " : correspondance sur le nom seul, confirmer l'identité (date et lieu de naissance, nationalité, SIREN) avant toute conclusion."}{" "}
                <SourceRefs ids={d.source_id ? [d.source_id] : []} invId={invId} />
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
