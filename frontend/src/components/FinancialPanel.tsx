"use client";
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, Legend, ResponsiveContainer, CartesianGrid, LineChart, Line, ReferenceLine,
} from "recharts";
import { eur, pct } from "@/lib/api";
import { TrendsBlock } from "@/components/SectorPanel";

const C = { s1: "#257de0", s2: "#f47230", s3: "#00b894" };
const axis = { fontSize: 11, fill: "#64748b" };

function compact(v: number) {
  return new Intl.NumberFormat("fr-FR", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}

export default function FinancialPanel({ analysis }: { analysis: any }) {
  if (!analysis || !analysis.series?.length)
    return (
      <div className="card p-6 text-sm text-slate-600">
        Aucun compte annuel public disponible pour cette entité dans le jeu ouvert INPI/BCE (comptes confidentiels, non
        déposés, entreprise non soumise à publication ou publication en attente).
      </div>
    );
  const s = analysis.series.map((r: any) => ({ ...r, label: String(r.annee) }));
  const last = s[s.length - 1];
  const L = analysis.libelles;
  const tiles = [
    ["Chiffre d'affaires", eur(last.chiffre_d_affaires, true), analysis.croissance.at(-1)?.chiffre_d_affaires],
    ["EBE", eur(last.ebe, true), analysis.croissance.at(-1)?.ebe],
    ["Résultat net", eur(last.resultat_net, true), analysis.croissance.at(-1)?.resultat_net],
    ["Autonomie financière", pct(last.autonomie_financiere), null],
    ["Taux d'endettement", pct(last.taux_d_endettement), null],
    ["Effectif (Sirene)", analysis.effectifs?.libelle || "n.c.", null],
  ];
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {tiles.map(([k, v, g]) => (
          <div key={k as string} className="card p-4">
            <div className="text-xs text-slate-500">{k}</div>
            <div className="mt-1 text-xl font-semibold tabular-nums">{v as string}</div>
            {g !== null && g !== undefined && (
              <div className={`text-xs ${Number(g) < 0 ? "text-red-600" : Number(g) > 0 ? "text-emerald-700" : "text-slate-500"}`}>
                {Number(g) > 0 ? "▲" : Number(g) < 0 ? "▼" : "="} {pct(Math.abs(Number(g)))} sur un an
              </div>
            )}
          </div>
        ))}
      </div>
      {analysis.alertes_donnees?.map((a: string) => (
        <div key={a} className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">{a}</div>
      ))}
      <div className="text-xs text-slate-500">
        Périmètre : comptes {analysis.perimetre === "social" ? "sociaux" : "consolidés"} ·
        Dernier exercice : {last.exercice} (bilan {last.type_bilan === "K" ? "consolidé" : last.type_bilan === "S" ? "simplifié" : "complet"}) ·
        TCAM du CA : {pct(analysis.tcam_ca)}
        {analysis.ca_par_salarie_estime ? ` · CA par salarié estimé : ${eur(analysis.ca_par_salarie_estime)}` : ""}
      </div>

      <TrendsBlock tendances={analysis.tendances} unites={analysis.unites} />

      <div className="grid gap-6 xl:grid-cols-2">
        <div className="card p-4">
          <h3 className="mb-2 text-sm font-semibold">Activité et rentabilité (€)</h3>
          <ResponsiveContainer width="100%" height={280}>
            <BarChart data={s} barGap={2} barCategoryGap="22%">
              <CartesianGrid vertical={false} stroke="#eef2f6" />
              <XAxis dataKey="label" tick={axis} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={compact} tick={axis} axisLine={false} tickLine={false} width={56} />
              <Tooltip formatter={(v: any) => eur(v)} cursor={{ fill: "#f1f5f9" }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <ReferenceLine y={0} stroke="#94a3b8" />
              <Bar dataKey="chiffre_d_affaires" name={L.chiffre_d_affaires} fill={C.s1} radius={[4, 4, 0, 0]} />
              <Bar dataKey="ebe" name="EBE" fill={C.s2} radius={[4, 4, 0, 0]} />
              <Bar dataKey="resultat_net" name="Résultat net" fill={C.s3} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="card p-4">
          <h3 className="mb-2 text-sm font-semibold">Marges (% du CA)</h3>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={s}>
              <CartesianGrid vertical={false} stroke="#eef2f6" />
              <XAxis dataKey="label" tick={axis} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={(v) => `${v} %`} tick={axis} axisLine={false} tickLine={false} width={50} />
              <Tooltip formatter={(v: any) => pct(v)} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <ReferenceLine y={0} stroke="#94a3b8" />
              <Line dataKey="marge_ebe" name="Marge d'EBE" stroke={C.s1} strokeWidth={2} dot={{ r: 4 }} connectNulls />
              <Line dataKey="marge_nette" name="Marge nette" stroke={C.s2} strokeWidth={2} dot={{ r: 4 }} connectNulls />
              <Line dataKey="caf_sur_ca" name="CAF / CA" stroke={C.s3} strokeWidth={2} dot={{ r: 4 }} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <div className="card p-4 xl:col-span-2">
          <h3 className="mb-2 text-sm font-semibold">Structure financière (%)</h3>
          <ResponsiveContainer width="100%" height={240}>
            <LineChart data={s}>
              <CartesianGrid vertical={false} stroke="#eef2f6" />
              <XAxis dataKey="label" tick={axis} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={(v) => `${v} %`} tick={axis} axisLine={false} tickLine={false} width={50} />
              <Tooltip formatter={(v: any) => pct(v)} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line dataKey="autonomie_financiere" name="Autonomie financière" stroke={C.s1} strokeWidth={2} dot={{ r: 4 }} connectNulls />
              <Line dataKey="taux_d_endettement" name="Taux d'endettement" stroke={C.s2} strokeWidth={2} dot={{ r: 4 }} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr>
              <th className="th">Indicateur</th>
              {s.map((r: any) => <th key={r.exercice} className="th text-right">{r.exercice}</th>)}
            </tr>
          </thead>
          <tbody>
            {["chiffre_d_affaires", "marge_brute", "ebe", "ebit", "resultat_net"].map((k) => (
              <tr key={k}><td className="td">{L[k]}</td>{s.map((r: any) => <td key={r.exercice} className="td text-right tabular-nums">{eur(r[k])}</td>)}</tr>
            ))}
            {["marge_nette", "marge_ebe", "caf_sur_ca", "resultat_courant_avant_impots_sur_ca", "autonomie_financiere", "taux_d_endettement", "poids_bfr_exploitation_sur_ca"].map((k) => (
              <tr key={k}><td className="td">{L[k]}</td>{s.map((r: any) => <td key={r.exercice} className="td text-right tabular-nums">{pct(r[k])}</td>)}</tr>
            ))}
            {["ratio_de_liquidite", "capacite_de_remboursement", "couverture_des_interets", "poids_bfr_exploitation_sur_ca_jours", "credit_clients_jours", "credit_fournisseurs_jours", "rotation_des_stocks_jours"].map((k) => (
              <tr key={k}><td className="td">{L[k]}</td>{s.map((r: any) => <td key={r.exercice} className="td text-right tabular-nums">{r[k] ?? "n.c."}</td>)}</tr>
            ))}
          </tbody>
        </table>
        <div className="border-t border-slate-100 p-3 text-xs text-slate-500">
          Source : ratios INPI/BCE (data.economie.gouv.fr). {analysis.disponibilite.capitaux_propres} {analysis.disponibilite.tresorerie}
        </div>
      </div>
    </div>
  );
}
