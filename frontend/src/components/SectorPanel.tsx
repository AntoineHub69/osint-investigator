"use client";
import { useState } from "react";
import { BarChart3, Loader2, TrendingDown, TrendingUp, Minus } from "lucide-react";
import { api, eur, pct } from "@/lib/api";

function fmt(v: any, unite: string) {
  if (v === null || v === undefined) return "n.c.";
  if (unite === "pct") return pct(v);
  if (unite === "eur") return eur(v, true);
  if (unite === "jours") return `${Math.round(v)} j`;
  return Number(v).toLocaleString("fr-FR", { maximumFractionDigits: 2 });
}

export function TrendsBlock({ tendances, unites }: { tendances: any[]; unites: Record<string, string> }) {
  if (!tendances?.length) return null;
  return (
    <div className="card p-4">
      <h3 className="mb-3 text-sm font-semibold">Tendances sur la période</h3>
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {tendances.map((t) => {
          const Icon = t.sens.startsWith("hausse") ? TrendingUp : t.sens.startsWith("baisse") ? TrendingDown : Minus;
          const color = t.favorable === true ? "text-emerald-700" : t.favorable === false ? "text-red-600" : "text-slate-500";
          return (
            <div key={t.indicateur} className="flex items-start gap-2 rounded-lg border border-slate-100 p-2 text-sm">
              <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${color}`} />
              <div>
                <div className="font-medium">{t.libelle} : <span className={color}>{t.sens}</span></div>
                <div className="text-xs text-slate-500">
                  {t.periode} : {fmt(t.de, unites[t.indicateur])} → {fmt(t.a, unites[t.indicateur])}
                  {t.variation_pct !== null && Math.abs(t.variation_pct) < 10000 ? ` (${t.variation_pct > 0 ? "+" : ""}${t.variation_pct} %)` : ""}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function SectorPanel({ invId, benchmark, onDone }: { invId: string; benchmark: any; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const compute = async () => {
    setBusy(true); setErr(null);
    try { await api(`/api/investigations/${invId}/benchmark`, { method: "POST" }); onDone(); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="card p-4">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">Comparaison avec le secteur</h3>
        <button className="btn-ghost text-xs" onClick={compute} disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <BarChart3 className="h-4 w-4" />} {benchmark ? "Recalculer" : "Calculer"}
        </button>
      </div>
      {err && <p className="mb-2 text-xs text-red-700">{err}</p>}
      {!benchmark ? (
        <p className="text-sm text-slate-500">Pas encore calculée pour cette investigation. Le calcul prend environ 20 secondes.</p>
      ) : (
        <>
          <p className="mb-3 text-xs text-slate-500">
            Code NAF {benchmark.naf}{benchmark.tranches?.length ? `, tailles voisines` : ""} : {benchmark.societes_du_secteur} sociétés actives,
            {" "}{benchmark.societes_interrogees} interrogées, {benchmark.comptes_trouves} avec des comptes publics,
            {" "}<strong>{benchmark.echantillon} retenues</strong>{benchmark.filtre_ca ? ` (${benchmark.filtre_ca})` : ""}.
            Exercice de la cible : {benchmark.exercice_cible}.
          </p>
          {benchmark.avertissement && <div className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">{benchmark.avertissement}</div>}
          {benchmark.suffisant && (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead><tr><th className="th">Ratio</th><th className="th text-right">Entreprise</th><th className="th text-right">1er quartile</th>
                  <th className="th text-right">Médiane</th><th className="th text-right">3e quartile</th><th className="th">Position</th></tr></thead>
                <tbody>
                  {Object.entries(benchmark.ratios).map(([k, r]: any) => (
                    <tr key={k}>
                      <td className="td">{r.libelle}</td>
                      <td className="td text-right font-medium tabular-nums">{fmt(r.valeur, r.unite)}</td>
                      <td className="td text-right tabular-nums text-slate-500">{fmt(r.q1, r.unite)}</td>
                      <td className="td text-right tabular-nums">{fmt(r.mediane, r.unite)}</td>
                      <td className="td text-right tabular-nums text-slate-500">{fmt(r.q3, r.unite)}</td>
                      <td className={`td text-xs ${r.position?.includes("défavorable") ? "text-red-600" : r.position?.includes("favorable") ? "text-emerald-700" : "text-slate-600"}`}>{r.position || "n.c."}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
