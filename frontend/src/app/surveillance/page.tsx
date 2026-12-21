"use client";
import { useState } from "react";
import useSWR from "swr";
import Link from "next/link";
import { Bell, Loader2, RefreshCw, Trash2, Plus, Mail } from "lucide-react";
import { api, dateFr, fetcher, SEVERITY } from "@/lib/api";

export default function Surveillance() {
  const { data: watches, mutate } = useSWR<any[]>("/api/watches", fetcher);
  const { data: alerts, mutate: mutateAlerts } = useSWR<any[]>("/api/alerts", fetcher);
  const [siren, setSiren] = useState("");
  const [emails, setEmails] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const run = (id: string, f: () => Promise<any>) => async (e?: React.FormEvent) => {
    e?.preventDefault(); setBusy(id); setMsg(null);
    try { const r = await f(); if (typeof r === "string") setMsg(r); await mutate(); await mutateAlerts(); }
    catch (err: any) { setMsg(err.message); }
    finally { setBusy(null); }
  };
  const unread = (alerts || []).filter((a) => !a.read).length;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Surveillance</h1>
        <p className="mt-1 text-sm text-slate-500">
          Les entreprises suivies sont vérifiées chaque jour : dirigeants, capital, siège, dénomination, procédure collective, comptes déposés,
          radiation, cessation et nouvelles annonces BODACC. Chaque vérification est comparée au dernier état connu de la société, y compris
          celui relevé par une investigation ; sans passage antérieur, la première vérification sert de référence.
          Tous les changements sont aussi inscrits au <Link className="underline" href="/changements">journal des changements</Link>.
        </p>
      </div>
      {msg && <div className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm">{msg}</div>}
      <form className="card flex flex-col gap-2 p-4 md:flex-row" onSubmit={run("add", async () => {
        await api("/api/watches", { method: "POST", body: JSON.stringify({ siren: siren.replace(/\s/g, ""), emails }) });
        setSiren(""); setEmails(""); return "Entreprise ajoutée : état de référence enregistré.";
      })}>
        <input className="input md:w-48" placeholder="SIREN (9 chiffres)" pattern="\s*(\d\s*){9}" required value={siren} onChange={(e) => setSiren(e.target.value)} />
        <input className="input flex-1" placeholder="E-mails à prévenir (facultatif, séparés par des virgules)" value={emails} onChange={(e) => setEmails(e.target.value)} />
        <button className="btn-primary" disabled={busy === "add"}>{busy === "add" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} Surveiller</button>
      </form>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Entreprises suivies <span className="text-sm font-normal text-slate-500">({watches?.length ?? 0})</span></h2>
          {!!watches?.length && (
            <button className="btn-ghost text-sm" disabled={!!busy} onClick={run("all", async () => {
              const r = await api("/api/watches/run", { method: "POST" }); return `${r.entreprises} entreprise(s) vérifiée(s), ${r.alertes} nouvelle(s) alerte(s).`;
            })}>{busy === "all" ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Tout vérifier maintenant</button>
          )}
        </div>
        <div className="card overflow-x-auto">
          <table className="w-full">
            <thead><tr><th className="th">Entreprise</th><th className="th">Dirigeants de référence</th><th className="th">Dernière vérification</th><th className="th">Alertes</th><th className="th"></th></tr></thead>
            <tbody>
              {(watches || []).map((w) => (
                <tr key={w.id}>
                  <td className="td">
                    {w.investigation_id ? <Link className="font-medium hover:underline" href={`/investigations/${w.investigation_id}`}>{w.label}</Link> : <span className="font-medium">{w.label}</span>}
                    <div className="text-xs text-slate-500">SIREN {w.siren}{w.emails && <> · <Mail className="inline h-3 w-3" /> {w.emails}</>}</div>
                    {w.last_error && <div className="text-xs text-red-700">Dernière vérification en échec : {w.last_error}</div>}
                  </td>
                  <td className="td text-xs text-slate-600">{w.dirigeants.slice(0, 4).join(" · ")}{w.dirigeants.length > 4 ? ` · +${w.dirigeants.length - 4}` : ""}</td>
                  <td className="td text-sm">{w.last_checked_at ? new Date(w.last_checked_at).toLocaleString("fr-FR") : "—"}</td>
                  <td className="td">{w.unread ? <span className="badge bg-red-50 text-red-700">{w.unread} non lue(s)</span> : <span className="text-xs text-slate-400">—</span>}</td>
                  <td className="td whitespace-nowrap text-right">
                    <button className="mr-2 text-slate-500 hover:text-slate-900" title="Vérifier maintenant" disabled={!!busy}
                      onClick={run(w.id, async () => { const r = await api(`/api/watches/${w.id}/check`, { method: "POST" }); return r.erreur ? `Échec : ${r.erreur}` : `${r.alertes} nouvelle(s) alerte(s) pour ${w.label}.`; })}>
                      {busy === w.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
                    </button>
                    <button className="text-red-600 hover:text-red-800" title="Arrêter la surveillance"
                      onClick={run("del" + w.id, async () => { if (!confirm(`Arrêter la surveillance de ${w.label} ?`)) return; await api(`/api/watches/${w.id}`, { method: "DELETE" }); })}>
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </td>
                </tr>
              ))}
              {!watches?.length && <tr><td className="td text-sm text-slate-500" colSpan={5}>Aucune entreprise suivie. Ajoutez un SIREN ci-dessus ou utilisez le bouton « Surveiller » d'une investigation.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-lg font-semibold"><Bell className="h-5 w-5" /> Alertes {unread ? <span className="badge bg-red-600 text-white">{unread}</span> : null}</h2>
          {unread > 0 && <button className="btn-ghost text-sm" onClick={run("read", async () => { await api("/api/alerts/read-all", { method: "POST" }); })}>Tout marquer comme lu</button>}
        </div>
        <div className="card divide-y divide-slate-100">
          {(alerts || []).map((a) => (
            <div key={a.id} className={`p-4 text-sm ${a.read ? "" : "bg-amber-50/40"}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`badge ${SEVERITY[a.severity]?.cls || ""}`}>{SEVERITY[a.severity]?.label || a.severity}</span>
                <span className="font-medium">{a.label}</span>
                <span>{a.url ? <a className="hover:underline" href={a.url} target="_blank" rel="noreferrer">{a.title}</a> : a.title}</span>
                <span className="ml-auto text-xs text-slate-500">{dateFr(a.created_at)}{a.emailed ? " · e-mail envoyé" : ""}</span>
              </div>
              {a.detail && <div className="mt-1 text-xs text-slate-600">{a.detail}</div>}
            </div>
          ))}
          {!alerts?.length && <p className="p-4 text-sm text-slate-500">Aucune alerte pour l'instant.</p>}
        </div>
      </section>
    </div>
  );
}
