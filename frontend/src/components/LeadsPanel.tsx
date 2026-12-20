"use client";
import { useState } from "react";
import { ChevronDown, ChevronRight, ExternalLink } from "lucide-react";

const STATUT: Record<string, [string, string]> = {
  alerte: ["À creuser", "bg-red-100 text-red-800"],
  rien_signale: ["Rien de signalé", "bg-emerald-100 text-emerald-800"],
  partiel: ["Données partielles", "bg-amber-100 text-amber-800"],
  manuel: ["Vérification manuelle", "bg-slate-200 text-slate-700"],
};

const eur = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v).toLocaleString("fr-FR")} €`);

/** Les pistes d'investigation : ce que la plateforme a vérifié, et ce qui reste à faire à la main. */
export default function LeadsPanel({ pistes }: { pistes: any[] }) {
  const [open, setOpen] = useState<string | null>(pistes.find((p) => p.statut === "alerte")?.id ?? null);
  return (
    <section className="card divide-y divide-slate-100">
      <h2 className="p-5 pb-3 font-semibold">Pistes d'investigation</h2>
      {pistes.map((p, i) => {
        const [lib, cls] = STATUT[p.statut] || STATUT.manuel;
        const isOpen = open === p.id;
        return (
          <div key={p.id} className="px-5 py-3">
            <button className="flex w-full items-start gap-2 text-left" onClick={() => setOpen(isOpen ? null : p.id)}>
              {isOpen ? <ChevronDown className="mt-0.5 h-4 w-4 shrink-0" /> : <ChevronRight className="mt-0.5 h-4 w-4 shrink-0" />}
              <span className="flex-1 text-sm font-medium">{i + 1}. {p.titre}</span>
              <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs ${cls}`}>{lib}</span>
            </button>
            <p className="ml-6 mt-1 text-xs text-slate-500">{p.resume}</p>
            {isOpen && (
              <div className="ml-6 mt-2 space-y-2 text-sm">
                {p.constats?.length > 0 && (
                  <ul className="space-y-1">
                    {p.constats.map((c: any, j: number) => (
                      <li key={j} className={c.alerte ? "text-red-800" : "text-slate-700"}>
                        • {c.texte}
                        {c.url && <a href={c.url} target="_blank" rel="noreferrer" className="ml-1 text-teal-700"><ExternalLink className="inline h-3 w-3" /></a>}
                      </li>
                    ))}
                  </ul>
                )}
                {p.chronologie?.length > 0 && (
                  <details className="text-xs text-slate-600">
                    <summary className="cursor-pointer">Chronologie ({p.chronologie.length} événements)</summary>
                    <ul className="mt-1 space-y-0.5">
                      {p.chronologie.map((t: any, j: number) => (
                        <li key={j}>{t.date || "?"} · {t.source} · {t.texte}
                          {t.url && <a href={t.url} target="_blank" rel="noreferrer" className="ml-1 text-teal-700"><ExternalLink className="inline h-3 w-3" /></a>}</li>
                      ))}
                    </ul>
                  </details>
                )}
                {p.flux?.length > 0 && (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead><tr className="text-left text-slate-500">
                        <th className="py-1 pr-2">Exercice</th><th className="pr-2 text-right">Subventions</th><th className="pr-2 text-right">% CA</th>
                        <th className="pr-2 text-right">Dividendes estimés</th><th className="pr-2 text-right">Résultat N-1</th>
                        <th className="pr-2 text-right">Dettes fin. diverses</th><th className="text-right">% bilan</th>
                      </tr></thead>
                      <tbody>
                        {p.flux.map((x: any) => (
                          <tr key={x.exercice} className="border-t border-slate-100">
                            <td className="py-1 pr-2">{x.exercice}</td>
                            <td className="pr-2 text-right">{eur(x.subventions_exploitation)}</td>
                            <td className="pr-2 text-right">{x.subventions_pct_ca ?? "–"}</td>
                            <td className="pr-2 text-right">{eur(x.distribution_estimee)}{x.distribution_indicative ? "*" : ""}</td>
                            <td className="pr-2 text-right">{eur(x.resultat_precedent)}</td>
                            <td className="pr-2 text-right">{eur(x.dettes_financieres_diverses)}</td>
                            <td className="text-right">{x.dfd_pct_bilan ?? "–"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p className="mt-1 text-[11px] text-slate-400">Dividendes estimés = capitaux propres N-1 + résultat N − capitaux propres N. * capital modifié la même année : estimation indicative.</p>
                  </div>
                )}
                {p.a_faire?.length > 0 && (
                  <div className="rounded-md bg-slate-50 p-2 text-xs text-slate-600">
                    <div className="mb-1 font-medium text-slate-700">Reste à vérifier manuellement</div>
                    <ul className="space-y-0.5">{p.a_faire.map((a: string, j: number) => <li key={j}>– {a}</li>)}</ul>
                  </div>
                )}
                {p.liens?.length > 0 && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    {p.liens.map((l: any) => (
                      <a key={l.url} href={l.url} target="_blank" rel="noreferrer" className="text-teal-700 underline">{l.label}</a>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
    </section>
  );
}
