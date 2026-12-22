"use client";
import { useState } from "react";
import { RotateCw, Scale } from "lucide-react";
import { LegalRefs, RedFlagCard } from "@/components/Blocks";
import { dateFr } from "@/lib/api";

const STATUS: Record<string, { label: string; cls: string }> = {
  signal: { label: "Signal", cls: "bg-red-600 text-white" },
  rien_releve: { label: "Rien relevé", cls: "bg-emerald-50 text-emerald-700" },
  donnees_manquantes: { label: "Données manquantes", cls: "bg-amber-100 text-amber-800" },
  manuel: { label: "Contrôle manuel", cls: "bg-slate-100 text-slate-600" },
};
const ORDER = ["signal", "rien_releve", "donnees_manquantes", "manuel"];

const countBy = (points: any[]): Record<string, number> =>
  points.reduce((acc: Record<string, number>, p) => ({ ...acc, [p.statut]: (acc[p.statut] || 0) + 1 }), {});

/** Encart de la synthèse : ce que la recherche a relevé, point par point. */
export function LegalitySummary({ data, onOpen }: { data: any; onOpen: () => void }) {
  if (!data) return null;
  const hits = data.points.filter((p: any) => p.statut === "signal");
  const n = countBy(data.points);
  return (
    <section className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold"><Scale className="h-4 w-4 text-teal-600" /> Contrôle de légalité</h2>
        <button className="text-sm font-medium text-teal-700 hover:underline" onClick={onOpen}>Voir la grille complète</button>
      </div>
      <p className="mt-1 text-sm text-slate-700">
        {hits.length ? `${hits.length} point(s) sur ${data.points.length} à examiner : ` : `Aucun signal sur les ${data.points.length} points de la grille. `}
        {hits.map((p: any) => p.titre).join(" ; ")}{hits.length ? "." : ""}
      </p>
      <p className="mt-1 text-xs text-slate-500">
        {n.rien_releve || 0} sans rien de relevé, {n.donnees_manquantes || 0} faute de données, {n.manuel || 0} à contrôler à la main. {data.avertissement}
      </p>
    </section>
  );
}

export default function LegalityPanel({ data, flags, invId, onRefresh, busy }:
  { data: any; flags?: any[]; invId: string; onRefresh: () => void; busy: boolean }) {
  // undefined : aucun choix fait, les signaux sont montrés d'abord s'il y en a
  const [choice, setFilter] = useState<string | null | undefined>(undefined);
  if (!data) return <p className="text-sm text-slate-500">Chargement…</p>;
  const filter = choice === undefined ? (data.points.some((p: any) => p.statut === "signal") ? "signal" : null) : choice;
  const byId = Object.fromEntries((flags || []).map((f) => [f.id, f]));
  const n = countBy(data.points);
  return (
    <div className="space-y-6">
      <section className="card p-5 text-sm text-slate-700">
        <p>{data.avertissement}</p>
        <p className="mt-2 text-xs text-slate-500">
          Données obtenues : {Object.entries(data.couverture).map(([k, v]) => `${k} (${v})`).join(", ")}. {data.nb_societes} société(s) dans le réseau.
          Textes relus le {dateFr(data.textes_verifies_le)}.
        </p>
        {data.a_actualiser && (
          <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">
            <span className="flex-1">Cette investigation date d'avant les derniers contrôles : un point « Rien relevé » peut ne pas avoir été contrôlé.</span>
            <button className="btn-ghost" disabled={busy} onClick={onRefresh}>
              <RotateCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} /> Appliquer aux données collectées
            </button>
          </div>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <button aria-pressed={!filter} onClick={() => setFilter(null)} className={`badge bg-slate-800 text-white ${filter ? "opacity-40" : ""}`}>
            Toute la grille · {data.points.length}
          </button>
          {ORDER.map((s) => (
            <button key={s} aria-pressed={filter === s} onClick={() => setFilter(filter === s ? null : s)}
              className={`badge ${STATUS[s].cls} ${filter && filter !== s ? "opacity-40" : ""}`}>
              {STATUS[s].label} · {n[s] || 0}
            </button>
          ))}
        </div>
      </section>
      {Object.entries(data.familles as Record<string, string>).map(([fam, title]) => {
        const points = data.points.filter((p: any) => p.famille === fam && (!filter || p.statut === filter));
        if (!points.length) return null;
        return (
          <section key={fam}>
            <h2 className="mb-2 font-semibold">{title}</h2>
            <ul className="space-y-3">
              {points.map((p: any) => (
                  <li key={p.id} className="card p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`badge ${STATUS[p.statut].cls}`}>{STATUS[p.statut].label}</span>
                      <span className="font-medium">{p.titre}</span>
                    </div>
                    {p.manquant.length > 0 && <p className="mt-1 text-sm text-amber-800">Il manque : {p.manquant.join(", ")}.</p>}
                    <p className="mt-1 text-sm text-slate-600">{p.limite}</p>
                    <LegalRefs refs={p.textes} />
                    {p.signaux.some((id: string) => byId[id]) && (
                      <div className="mt-3 space-y-2">
                        {p.signaux.filter((id: string) => byId[id]).map((id: string) => <RedFlagCard key={id} f={byId[id]} invId={invId} />)}
                      </div>
                    )}
                  </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
