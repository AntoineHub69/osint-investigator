"use client";
import { AlertTriangle, ExternalLink, FileText, Info, Search } from "lucide-react";
import { dateFr } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";

/** Décisions de sanction de la H2A (ex-H3C) : la source ne concerne que les commissaires aux comptes et leurs cabinets.
 *  Un résultat vide n'est jamais présenté comme un casier vierge. */
export default function H2aPanel({ data, invId }: { data: any; invId: string }) {
  if (!data)
    return (
      <div className="card p-5 text-sm text-slate-500">
        Recherche H2A non effectuée pour cette investigation (antérieure à cette fonction) : relancez l'investigation pour l'obtenir.
      </div>
    );
  const blocked = data.statut !== "ok";
  const cov = data.couverture || {};
  return (
    <div className="space-y-6">
      <section className="card border-amber-200 bg-amber-50/50 p-5">
        <div className="flex gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
          <div className="space-y-3 text-sm">
            <p>
              <b>La H2A (Haute autorité de l'audit, ex-H3C) ne sanctionne que les commissaires aux comptes et leurs cabinets.</b>{" "}
              Elle n'a aucun pouvoir sur les dirigeants d'entreprise en général. {cov.avertissement}
            </p>
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <div className="mb-1 font-medium text-emerald-800">Ce que la source couvre</div>
                <ul className="list-disc space-y-0.5 pl-5 text-slate-700">{(cov.couvre || []).map((c: string) => <li key={c}>{c}</li>)}</ul>
              </div>
              <div>
                <div className="mb-1 font-medium text-red-800">Ce qu'elle ne couvre pas</div>
                <ul className="list-disc space-y-0.5 pl-5 text-slate-700">{(cov.ne_couvre_pas || []).map((c: string) => <li key={c}>{c}</li>)}</ul>
              </div>
            </div>
          </div>
        </div>
      </section>

      {blocked ? (
        <section className="card border-red-200 p-5">
          <div className="flex items-center gap-2 text-sm font-medium text-red-800"><AlertTriangle className="h-4 w-4" /> Source inaccessible</div>
          <p className="mt-1 text-sm text-slate-700">{data.erreur} Aucun nom n'a pu être vérifié automatiquement.</p>
          <ul className="mt-3 space-y-1 text-sm">
            {(data.liens_manuels || []).map((l: any) => (
              <li key={l.url}><a href={l.url} target="_blank" rel="noreferrer" className="text-teal-700 hover:underline">{l.label} <ExternalLink className="inline h-3 w-3" /></a></li>
            ))}
          </ul>
        </section>
      ) : (
        <p className="text-sm text-slate-600">
          {data.decisions_total} décisions publiées examinées ({dateFr(data.periode?.debut)} – {dateFr(data.periode?.fin)}), dont {data.anonymes} publiées
          sous forme anonyme et donc impossibles à rattacher à un nom. <SourceRefs ids={data.source_id ? [data.source_id] : []} invId={invId} />
        </p>
      )}

      <section className="card overflow-x-auto">
        <table className="w-full">
          <thead><tr><th className="th">Nom recherché</th><th className="th">Rôle dans le dossier</th><th className="th">Résultat</th><th className="th"></th></tr></thead>
          <tbody>
            {(data.cibles || []).map((c: any) => (
              <tr key={c.entity_id} className="border-t border-slate-100">
                <td className="td font-medium">{c.label}</td>
                <td className="td text-sm text-slate-600">{c.role}</td>
                <td className="td text-sm">
                  {blocked ? <span className="text-amber-700">Non vérifié (source inaccessible)</span>
                    : c.correspondances ? <span className="font-medium text-red-700">{c.correspondances} décision(s) citant ce nom</span>
                    : <span className="text-slate-600">Aucune décision publiée à ce nom <span className="text-xs text-slate-500">(ne vaut pas absence de condamnation)</span></span>}
                </td>
                <td className="td text-right">
                  <a href={c.recherche_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-teal-700 hover:underline" title="Recherche préremplie sur le site de la H2A">
                    <Search className="h-3 w-3" /> H2A
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!data.cac_identifies && (
          <p className="border-t border-slate-100 px-4 py-3 text-xs text-slate-500">
            Aucun commissaire aux comptes déclaré au registre pour la ou les sociétés ciblées : seuls la cible et ses dirigeants ont été recherchés.
            Le nom du CAC figure dans le rapport joint aux comptes déposés (onglet Actes) : vous pouvez le chercher avec le lien ci-dessus.
          </p>
        )}
      </section>

      {(data.correspondances || []).length > 0 && (
        <section className="space-y-3">
          <h3 className="text-base font-semibold">Décisions citant un nom du dossier</h3>
          {data.correspondances.map((d: any, i: number) => (
            <div key={`${d.id}-${d.entity_id}-${i}`} className={`card p-4 ${d.sanction_prononcee ? "border-red-200" : ""}`}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <a href={d.url} target="_blank" rel="noreferrer" className="text-sm font-medium hover:underline">
                    {d.titre} <ExternalLink className="inline h-3 w-3 text-slate-400" />
                  </a>
                  <div className="text-xs text-slate-500">
                    {d.instance}{d.reference ? ` · ${d.reference}` : ""} · décision du {dateFr(d.date_decision || d.date_publication)}
                    {d.pdf && <> · <a href={d.pdf} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 hover:underline"><FileText className="h-3 w-3" />PDF</a></>}
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap gap-1">
                  {(d.natures || []).map((n: string) => (
                    <span key={n} className={`badge ${["mise hors de cause", "faute sans sanction", "sursis à statuer"].includes(n) ? "bg-slate-100 text-slate-700" : "bg-red-50 text-red-700"}`}>{n}</span>
                  ))}
                </div>
              </div>
              <div className="mt-2 text-sm text-slate-700">{d.extrait || d.resume}</div>
              <div className="mt-2 text-xs text-slate-500">
                Rattaché à <b>{d.entite}</b> ({d.role}) · homonymie {d.homonymie}
                {d.homonymie !== "faible" && " : la H2A ne publie pas de date de naissance, lire la décision pour confirmer l'identité."}
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
