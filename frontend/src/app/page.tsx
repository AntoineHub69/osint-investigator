"use client";
import useSWR from "swr";
import Link from "next/link";
import { fetcher, dateFr } from "@/lib/api";
import SearchLauncher from "@/components/SearchLauncher";
import StatusBadge from "@/components/StatusBadge";

export default function Dashboard() {
  const { data, error } = useSWR("/api/stats", fetcher, { refreshInterval: 5000 });
  const flags = data?.red_flags || {};
  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <section className="pt-4 md:pt-10">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-teal-600">Intelligence économique · OSINT · Audit</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight md:text-4xl">Lancer une investigation</h1>
        <p className="mt-2 max-w-2xl text-slate-600">
          Saisissez un SIREN, une dénomination ou le nom d'une personne : identité légale, dirigeants et mandats, sociétés liées,
          annonces BODACC, comptes publics, presse et signaux d'alerte sont collectés et croisés automatiquement.
        </p>
        <div className="mt-6">
          <SearchLauncher large />
        </div>
      </section>

      {error && <div className="card p-4 text-sm text-red-600">API injoignable : {error.message}</div>}

      <section className="grid grid-cols-2 gap-4 md:grid-cols-4">
        {[
          ["Investigations", data?.investigations ?? "–"],
          ["Entités analysées", data?.entites ?? "–"],
          ["Appels sources tracés", data?.sources_consultees ?? "–"],
          ["Alertes graves", (flags.critical || 0) + (flags.high || 0)],
        ].map(([k, v]) => (
          <div key={k as string} className="card p-5">
            <div className="text-sm text-slate-500">{k}</div>
            <div className="mt-1 text-3xl font-semibold tabular-nums">{v as any}</div>
          </div>
        ))}
      </section>

      <section className="card">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
          <h2 className="font-semibold">Investigations récentes</h2>
          <Link href="/investigations" className="text-sm text-teal-700 hover:underline">Tout voir</Link>
        </div>
        <ul className="divide-y divide-slate-100">
          {(data?.recentes || []).map((inv: any) => (
            <li key={inv.id}>
              <Link href={`/investigations/${inv.id}`} className="flex items-center gap-4 px-5 py-3 hover:bg-slate-50">
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{inv.title}</div>
                  <div className="text-xs text-slate-500">Lancée le {dateFr(inv.created_at)} · profondeur {inv.depth}</div>
                </div>
                <StatusBadge status={inv.status} progress={inv.progress} />
              </Link>
            </li>
          ))}
          {data && !data.recentes?.length && <li className="px-5 py-6 text-sm text-slate-500">Aucune investigation pour l'instant.</li>}
        </ul>
      </section>
    </div>
  );
}
