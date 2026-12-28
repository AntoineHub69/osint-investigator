"use client";
import { useRef, useState } from "react";
import useSWR from "swr";
import Link from "next/link";
import { Bell, Loader2, RefreshCw, Trash2, Plus, Mail, Upload } from "lucide-react";
import { api, dateFr, fetcher, SEVERITY } from "@/lib/api";

/** Vérifie par lots de 20 secondes, pour qu'une longue liste ne dépende pas d'une seule requête. */
async function checkAll(onStep: (text: string) => void, onlyNew = false) {
  let since = "", done = 0, alerts = 0, errors = 0;
  for (;;) {
    const r: any = await api(`/api/watches/run?budget=20${onlyNew ? "&nouvelles=true" : since ? `&depuis=${encodeURIComponent(since)}` : ""}`, { method: "POST" });
    since = r.depuis; done += r.entreprises; alerts += r.alertes; errors += r.erreurs;
    if (!r.restantes || !r.entreprises) return { done, alerts, errors };
    onStep(`Vérification : ${done} faite(s), ${r.restantes} restante(s)…`);
  }
}
const summary = (r: { done: number; alerts: number; errors: number }) =>
  `${r.done} entreprise(s) vérifiée(s), ${r.alerts} nouvelle(s) alerte(s)${r.errors ? `, ${r.errors} en échec (voir la liste)` : ""}.`;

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
          Les entreprises suivies sont vérifiées chaque jour : actes et comptes déposés à l&apos;INPI, dirigeants, capital, siège, dénomination, procédure collective, comptes déposés,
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

      <ImportList onDone={async () => { await mutate(); await mutateAlerts(); }} setMsg={setMsg} />
      {watches?.some((w) => w.inpi === "non_configure") && (
        <p className="text-sm text-amber-800">Le compte INPI n&apos;est pas configuré : les nouveaux actes ne sont pas surveillés, le BODACC et le registre le sont.</p>
      )}

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Entreprises suivies <span className="text-sm font-normal text-slate-500">({watches?.length ?? 0})</span></h2>
          {!!watches?.length && (
            <button className="btn-ghost text-sm" disabled={!!busy} onClick={run("all", async () => {
              return summary(await checkAll(setMsg));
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
                    {w.inpi === "erreur" && <div className="text-xs text-amber-800">INPI injoignable à la dernière vérification : actes non comparés.</div>}
                    {w.introuvable && <div className="text-xs text-amber-800">SIREN absent de l&apos;Annuaire et du BODACC : à vérifier.</div>}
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

const STATUS: Record<string, [string, string]> = {
  ok: ["Reconnue", "bg-emerald-50 text-emerald-700"], a_choisir: ["À choisir", "bg-amber-100 text-amber-800"], deja_suivie: ["Déjà suivie", "bg-slate-100 text-slate-600"],
  doublon: ["Doublon", "bg-slate-100 text-slate-600"], introuvable: ["Introuvable", "bg-red-50 text-red-700"], invalide: ["SIREN invalide", "bg-red-50 text-red-700"],
  erreur: ["Annuaire injoignable", "bg-red-50 text-red-700"],
};

/** Import d'une liste : reconnaissance, choix des noms ambigus, puis ajout. Rien n'est ajouté sans validation. */
function ImportList({ onDone, setMsg }: { onDone: () => Promise<void>; setMsg: (m: string | null) => void }) {
  const [text, setText] = useState("");
  const [emails, setEmails] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [chosen, setChosen] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const picked: { siren: string; label: string }[] = [];
  (preview?.lignes || []).forEach((l: any, i: number) => {
    const c = l.statut === "ok" ? l : l.choix.find((x: any) => x.siren === chosen[i]);
    if (c?.siren && !picked.some((p) => p.siren === c.siren)) picked.push({ siren: c.siren, label: c.label });
  });
  const guard = async (f: () => Promise<void>) => {
    setBusy(true); setMsg(null);
    try { await f(); } catch (e: any) { setMsg(e.message); } finally { setBusy(false); }
  };
  const recognise = () => guard(async () => {
    setChosen({}); setPreview(await api("/api/watches/preview", { method: "POST", body: JSON.stringify({ texte: text }) }));
  });
  const add = () => guard(async () => {
    const r = await api("/api/watches/import", { method: "POST", body: JSON.stringify({ entreprises: picked, emails }) });
    setPreview(null); setText("");
    setMsg(`${r.ajoutees} entreprise(s) ajoutée(s). Enregistrement de leur état de référence…`);
    await onDone();
    const c = await checkAll(setMsg, true);
    setMsg(`${r.ajoutees} entreprise(s) ajoutée(s), ${c.done} référence(s) enregistrée(s)${c.errors ? `, ${c.errors} en échec (voir la liste)` : ""}.`);
    await onDone();
  });

  return (
    <details className="card p-4">
      <summary className="cursor-pointer font-medium">Importer une liste</summary>
      <div className="mt-3 space-y-3">
        <label className="block text-sm">
          <span className="mb-1 block text-slate-600">Une entreprise par ligne : SIREN, SIRET ou nom (200 au plus). Un copier-coller de tableur convient.</span>
          <textarea className="input h-32 w-full font-mono text-sm" value={text} onChange={(e) => { setText(e.target.value); setPreview(null); }} />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input ref={file} type="file" accept=".csv,.txt,text/plain,text/csv" className="hidden" aria-label="Fichier CSV ou texte"
            onChange={async (e) => { const f = e.target.files?.[0]; if (f) { setText(await f.text()); setPreview(null); } e.target.value = ""; }} />
          <button type="button" className="btn-ghost" onClick={() => file.current?.click()}><Upload className="h-4 w-4" /> Fichier CSV ou texte</button>
          <button type="button" className="btn-primary" disabled={busy || !text.trim()} onClick={recognise}>{busy && <Loader2 className="h-4 w-4 animate-spin" />} Reconnaître la liste</button>
        </div>
        {preview && (
          <>
            {preview.ignorees > 0 && <p className="text-sm text-amber-800">{preview.ignorees} ligne(s) au-delà de {preview.maximum} ignorée(s) : importez-les séparément.</p>}
            <div className="max-h-96 overflow-auto">
              <table className="w-full">
                <thead><tr><th className="th">Ligne</th><th className="th">État</th><th className="th">Entreprise retenue</th></tr></thead>
                <tbody>
                  {preview.lignes.map((l: any, i: number) => (
                    <tr key={i}>
                      <td className="td text-sm">{l.saisie}</td>
                      <td className="td"><span className={`badge ${STATUS[l.statut]?.[1]}`}>{STATUS[l.statut]?.[0]}</span></td>
                      <td className="td text-sm">
                        {l.statut === "a_choisir" ? (
                          <select className="input" aria-label={`Entreprise pour ${l.saisie}`} value={chosen[i] || ""} onChange={(e) => setChosen({ ...chosen, [i]: e.target.value })}>
                            <option value="">Ne pas importer</option>
                            {l.choix.map((c: any) => <option key={c.siren} value={c.siren} disabled={c.suivie}>{c.label} ({c.siren}{c.commune ? `, ${c.commune}` : ""}{c.fermee ? ", cessée" : ""}{c.suivie ? ", déjà suivie" : ""})</option>)}
                          </select>
                        ) : l.siren ? <>{l.label} <span className="text-xs text-slate-500">{l.siren}</span></> : "Aucune"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex flex-col gap-2 md:flex-row">
              <input className="input flex-1" aria-label="E-mails à prévenir" placeholder="E-mails à prévenir (facultatif, séparés par des virgules)" value={emails} onChange={(e) => setEmails(e.target.value)} />
              <button type="button" className="btn-primary" disabled={busy || !picked.length} onClick={add}>{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} Surveiller {picked.length} entreprise(s)</button>
            </div>
          </>
        )}
      </div>
    </details>
  );
}
