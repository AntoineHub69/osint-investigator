"use client";
import { useState } from "react";
import { SEVERITY } from "@/lib/api";

export const LEVEL: Record<string, string> = {
  critique: "bg-red-100 text-red-800", "élevé": "bg-orange-100 text-orange-800",
  "modéré": "bg-amber-100 text-amber-800", faible: "bg-slate-100 text-slate-700",
};

const BAR: Record<string, string> = { critique: "bg-red-600", "élevé": "bg-orange-500", "modéré": "bg-amber-400", faible: "bg-slate-400" };

/** Score global de l'investigation, avec les points apportés par chaque signal : leur somme est le score. */
export default function ScorePanel({ detail, onOpen }: { detail: any; onOpen: () => void }) {
  const [all, setAll] = useState(false);
  if (!detail) return null;
  const rows = all ? detail.signaux : detail.signaux.slice(0, 6);
  return (
    <section className="card p-5">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-semibold">Score de risque</h2>
        <span className="text-2xl font-semibold tabular-nums">{detail.score}/100</span>
        <span className={`badge ${LEVEL[detail.niveau]}`}>{detail.niveau}</span>
        {detail.incomplet && <span className="badge bg-amber-100 text-amber-800">incomplet</span>}
      </div>
      <p className="mt-1 text-xs text-slate-500">
        Ordre de priorité pour l&apos;examen du dossier, pas une probabilité de fraude. Chaque signal pèse selon sa gravité, sa confiance et sa proximité avec la cible.
      </p>
      {detail.dimensions && (
        <div className="mt-3 grid gap-x-8 gap-y-2 sm:grid-cols-2">
          {detail.dimensions.map((d: any) => (
            <div key={d.id}>
              <div className="flex justify-between text-sm"><span>{d.nom}</span><span className="tabular-nums text-slate-600">{d.score}/100</span></div>
              <div className="h-2 rounded bg-slate-200" role="meter" aria-label={d.nom} aria-valuemin={0} aria-valuemax={100} aria-valuenow={d.score}>
                <div className={`h-2 rounded ${BAR[d.niveau]}`} style={{ width: `${d.score}%` }} />
              </div>
            </div>
          ))}
        </div>
      )}
      {detail.facteurs?.length > 0 && (
        <div className="mt-3 text-sm">
          <h3 className="font-medium">Ce qui tire le score vers le haut</h3>
          <ol className="list-decimal pl-5 text-slate-700">
            {detail.facteurs.map((s: any) => <li key={s.flag_id}>{s.titre} <span className="text-slate-500">({s.points.toLocaleString("fr-FR")} points)</span></li>)}
          </ol>
        </div>
      )}
      {detail.faisceaux?.map((c: any) => (
        <p key={c.nom} className="mt-2 text-sm text-slate-700"><b>Indices concordants</b> (poids × {c.coefficient.toLocaleString("fr-FR")}) : {c.nom}.</p>
      ))}
      {detail.incomplet && (
        <p className="mt-2 text-sm text-amber-800">
          Le score peut être sous-estimé : données manquantes pour {detail.sources_manquantes.join(", ")}.
        </p>
      )}
      {detail.controles_interrompus?.length > 0 && (
        <p className="mt-2 text-sm text-amber-800">
          Contrôles non effectués, données inexploitables : {detail.controles_interrompus.join(", ")}.
        </p>
      )}
      {detail.plafonne && <p className="mt-2 text-sm text-slate-600">Score plafonné : aucun signal n&apos;est critique ou élevé.</p>}
      {rows.length ? (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full">
            <thead><tr><th className="th">Signal</th><th className="th">Gravité</th><th className="th text-right">Confiance</th><th className="th text-right">Points</th></tr></thead>
            <tbody>
              {rows.map((s: any) => (
                <tr key={s.flag_id} className="hover:bg-slate-50">
                  <td className="td">
                    <button className="text-left hover:underline" onClick={onOpen}>{s.titre}</button>
                    {(s.proximite < 1 || s.repetition > 0 || s.anciennete < 1 || s.concordance > 1) && (
                      <div className="text-xs text-slate-500">
                        {[s.proximite < 1 && `entité liée : compte pour ${Math.round(s.proximite * 100)} %`, s.repetition > 0 && "règle déjà relevée ailleurs : poids réduit",
                          s.anciennete < 1 && `fait ancien, sans suite connue : compte pour ${Math.round(s.anciennete * 100)} %`, s.concordance > 1 && "concorde avec d'autres indices : poids renforcé"].filter(Boolean).join(" · ")}
                      </div>
                    )}
                  </td>
                  <td className="td"><span className={`badge ${SEVERITY[s.gravite]?.cls}`}>{SEVERITY[s.gravite]?.label}</span></td>
                  <td className="td text-right tabular-nums">{Math.round(s.confiance * 100)} %</td>
                  <td className="td text-right font-medium tabular-nums">{s.points.toLocaleString("fr-FR", { minimumFractionDigits: 1 })}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {detail.signaux.length > 6 && (
            <button className="mt-2 text-sm text-teal-700 underline" onClick={() => setAll(!all)}>
              {all ? "Réduire" : `Voir les ${detail.signaux.length} signaux comptés`}
            </button>
          )}
        </div>
      ) : <p className="mt-3 text-sm text-slate-600">Aucun signal n&apos;apporte de points.</p>}
    </section>
  );
}
