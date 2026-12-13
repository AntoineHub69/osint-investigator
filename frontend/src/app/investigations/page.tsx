"use client";
import useSWR from "swr";
import Link from "next/link";
import { Trash2, RotateCw } from "lucide-react";
import { api, fetcher, dateFr } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";
import SearchLauncher from "@/components/SearchLauncher";

export default function Investigations() {
  const { data, mutate } = useSWR<any[]>("/api/investigations", fetcher, { refreshInterval: 4000 });
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-2xl font-semibold">Investigations</h1>
      <SearchLauncher />
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr>
              <th className="th">Cible</th>
              <th className="th">Statut</th>
              <th className="th">Profondeur</th>
              <th className="th">Entités</th>
              <th className="th">Alertes</th>
              <th className="th">Lancée le</th>
              <th className="th"></th>
            </tr>
          </thead>
          <tbody>
            {(data || []).map((inv) => (
              <tr key={inv.id} className="hover:bg-slate-50">
                <td className="td">
                  <Link href={`/investigations/${inv.id}`} className="font-medium hover:underline">{inv.title}</Link>
                  <div className="text-xs text-slate-500">Requête : {inv.query}</div>
                </td>
                <td className="td"><StatusBadge status={inv.status} progress={inv.progress} /></td>
                <td className="td">{inv.depth}</td>
                <td className="td tabular-nums">{inv.counts?.entities}</td>
                <td className="td tabular-nums">{inv.counts?.red_flags}</td>
                <td className="td">{dateFr(inv.created_at)}</td>
                <td className="td whitespace-nowrap text-right">
                  <button title="Relancer" className="p-1 text-slate-400 hover:text-slate-700" disabled={inv.status === "running"}
                    onClick={async () => { await api(`/api/investigations/${inv.id}/rerun`, { method: "POST" }); mutate(); }}>
                    <RotateCw className="h-4 w-4" />
                  </button>
                  <button title="Supprimer" className="p-1 text-slate-400 hover:text-red-600"
                    onClick={async () => { if (confirm("Supprimer cette investigation ?")) { await api(`/api/investigations/${inv.id}`, { method: "DELETE" }); mutate(); } }}>
                    <Trash2 className="h-4 w-4" />
                  </button>
                </td>
              </tr>
            ))}
            {data && !data.length && <tr><td className="td text-slate-500" colSpan={7}>Aucune investigation.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}
