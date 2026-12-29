"use client";
import { useState } from "react";
import useSWR from "swr";
import Link from "next/link";
import { Trash2, RotateCw, Square } from "lucide-react";
import { api, fetcher, dateFr } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";
import SearchLauncher from "@/components/SearchLauncher";
import { LEVEL } from "@/components/ScorePanel";
import { useAction } from "@/lib/useAction";

export default function Investigations() {
  const { data, mutate } = useSWR<any[]>("/api/investigations", fetcher, {
    // Une lecture d'actes peut durer des heures : la liste est alors relue moins souvent
    refreshInterval: (d) => (d?.some((i) => (i.status === "running" || i.status === "pending") && !i.lecture) ? 4000 : 15000),
  });
  const { run, error, busy, clear } = useAction();
  const [byScore, setByScore] = useState(false);
  const rows = byScore ? [...(data || [])].sort((a, b) => (b.risk_score ?? -1) - (a.risk_score ?? -1)) : data || [];
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          {error} <button className="ml-2 underline" onClick={clear}>Fermer</button>
        </div>
      )}
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Investigations</h1>
        {(data || []).some((i) => i.status === "running" || i.status === "pending") && (
          <button className="btn border border-red-200 bg-white text-red-700 hover:bg-red-50"
            onClick={run(async () => {
              if (!confirm("Arrêter toutes les investigations en cours ? Les données collectées sont conservées.")) return;
              await api("/api/investigations/stop-all", { method: "POST" }); mutate();
            })}>
            <Square className="h-4 w-4 fill-current" /> Tout arrêter
          </button>
        )}
      </div>
      <SearchLauncher />
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr>
              <th className="th">Cible</th>
              <th className="th">Statut</th>
              <th className="th" aria-sort={byScore ? "descending" : "none"}>
                <button className="uppercase hover:underline" title={byScore ? "Revenir à l'ordre chronologique" : "Trier par score décroissant"} onClick={() => setByScore(!byScore)}>Score {byScore ? "↓" : "↕"}</button>
              </th>
              <th className="th">Profondeur</th>
              <th className="th">Entités</th>
              <th className="th">Alertes</th>
              <th className="th">Lancée le</th>
              <th className="th"></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((inv) => (
              <tr key={inv.id} className="hover:bg-slate-50">
                <td className="td">
                  <Link href={`/investigations/${inv.id}`} className="font-medium hover:underline">{inv.title}</Link>
                  <div className="text-xs text-slate-500">Requête : {inv.query}</div>
                </td>
                <td className="td"><StatusBadge status={inv.status} progress={inv.progress} lecture={inv.lecture} /></td>
                <td className="td whitespace-nowrap tabular-nums">
                  {inv.risk_score === null || (inv.status !== "done" && !inv.lecture) ? <span className="text-slate-400">n.c.</span> : (
                    <span className={`badge ${LEVEL[inv.risk_niveau]}`} title={inv.risk_incomplet ? "Incomplet : une source essentielle manquait" : undefined}>
                      {inv.risk_score}/100{inv.risk_incomplet ? " *" : ""}
                    </span>
                  )}
                </td>
                <td className="td">{inv.depth}</td>
                <td className="td tabular-nums">{inv.counts?.entities}</td>
                <td className="td tabular-nums">{inv.counts?.red_flags}</td>
                <td className="td">{dateFr(inv.created_at)}</td>
                <td className="td whitespace-nowrap text-right">
                  {(inv.status === "running" || inv.status === "pending") && (
                    <button title="Arrêter" className="p-1 text-red-500 hover:text-red-700"
                      onClick={run(async () => { await api(`/api/investigations/${inv.id}/stop`, { method: "POST" }); mutate(); })}>
                      <Square className="h-4 w-4 fill-current" />
                    </button>
                  )}
                  <button title="Relancer" className="p-1 text-slate-400 hover:text-slate-700" disabled={busy || inv.status === "running" || inv.status === "pending"}
                    onClick={run(async () => { await api(`/api/investigations/${inv.id}/rerun`, { method: "POST" }); mutate(); })}>
                    <RotateCw className="h-4 w-4" />
                  </button>
                  <button title="Supprimer" className="p-1 text-slate-400 hover:text-red-600"
                    onClick={run(async () => { if (confirm("Supprimer cette investigation ?")) { await api(`/api/investigations/${inv.id}`, { method: "DELETE" }); mutate(); } })}>
                    <Trash2 className="h-4 w-4" />
                  </button>
                </td>
              </tr>
            ))}
            {data && !data.length && <tr><td className="td text-slate-500" colSpan={8}>Aucune investigation.</td></tr>}
          </tbody>
        </table>
      </div>
      {rows.some((i) => i.risk_incomplet) && <p className="text-xs text-slate-500">* Score incomplet : une source essentielle était indisponible ou non configurée.</p>}
    </div>
  );
}
