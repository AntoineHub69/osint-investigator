"use client";
import { Suspense, useState } from "react";
import useSWR from "swr";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { GitCompare, Loader2, Plus, X } from "lucide-react";
import { apiFile, dateFr, fetcher } from "@/lib/api";

const MAX = 5;
const euros = (v: number | null | undefined) => (v == null ? "n.c." : v.toLocaleString("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }));

export default function Page() {
  return (
    <Suspense fallback={<div className="p-8 text-slate-500">Chargement…</div>}>
      <Compare />
    </Suspense>
  );
}

function Compare() {
  const search = useSearchParams();
  const router = useRouter();
  // Les anciens liens « ?a=…&b=… » restent valables
  const asked = (search.get("ids") || [search.get("a"), search.get("b")].filter(Boolean).join(",")).split(",").filter(Boolean);
  const [picked, setPicked] = useState<string[]>([...asked, "", ""].slice(0, Math.max(2, asked.length)));
  const { data: invs } = useSWR<any[]>("/api/investigations", fetcher);
  const { data, error, isLoading } = useSWR<any>(asked.length >= 2 ? `/api/compare?ids=${asked.join(",")}` : null, fetcher);
  const done = (invs || []).filter((i) => i.status === "done" || i.status === "stopped");
  const chosen = picked.filter(Boolean);
  const twice = new Set(chosen).size !== chosen.length;

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Comparer des sociétés</h1>
        <p className="mt-1 text-sm text-slate-500">
          Superpose 2 à {MAX} investigations : dirigeants et sociétés communs, adresses partagées, commissaires aux comptes communs et flux financiers connus,
          avec le chemin qui relie chaque point commun à chaque cible.
        </p>
      </div>
      <form className="card space-y-3 p-4" onSubmit={(e) => { e.preventDefault(); if (chosen.length >= 2 && !twice) router.replace(`/comparer?ids=${chosen.join(",")}`); }}>
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {picked.map((value, i) => (
            <label key={i} className="text-sm">
              <span className="mb-1 flex justify-between text-slate-600">Investigation {i + 1}
                {picked.length > 2 && <button type="button" aria-label={`Retirer l'investigation ${i + 1}`} onClick={() => setPicked(picked.filter((_, j) => j !== i))}><X className="h-4 w-4" /></button>}
              </span>
              <select className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2" value={value} onChange={(e) => setPicked(picked.map((v, j) => (j === i ? e.target.value : v)))}>
                <option value="">Choisir…</option>
                {done.map((x) => <option key={x.id} value={x.id}>{x.title} ({x.counts?.entities ?? "?"} entités)</option>)}
              </select>
            </label>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          {picked.length < MAX && <button type="button" className="btn-ghost" onClick={() => setPicked([...picked, ""])}><Plus className="h-4 w-4" /> Ajouter une société</button>}
          <button className="btn-primary" disabled={chosen.length < 2 || twice}><GitCompare className="h-4 w-4" /> Comparer</button>
        </div>
      </form>
      {twice && <p className="text-sm text-amber-700">Choisissez des investigations différentes.</p>}
      {isLoading && <div className="flex items-center gap-2 text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Comparaison…</div>}
      {error && <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{String(error.message || error)}</div>}
      {data && <Result data={data} />}
    </div>
  );
}

function EntLink({ e }: { e: any }) {
  return <Link className="font-medium text-teal-700 hover:underline" href={`/investigations/${e.investigation_id}/entities/${e.id}`}>{e.label}</Link>;
}

/** Place d'un point commun dans un réseau : rôle direct auprès de la cible, sinon chemin. */
function Place({ p, target }: { p: any; target: string }) {
  if (!p) return <span className="text-slate-400">Absent</span>;
  if (p.is_root) return <span className="font-medium">La cible elle-même</span>;
  if (p.controle) {
    const others = p.controle.filter((c: string) => c !== target);
    return <span>{p.controle_la_cible ? "Contrôle la cible" : "Contrôle"}{others.length ? `${p.controle_la_cible ? " et " : " "}${others.join(", ")}` : ""}</span>;
  }
  return (
    <div>
      {p.roles.map((r: string, i: number) => <div key={i} className={p.dirige_la_cible ? "font-medium" : ""}>{r[0].toUpperCase() + r.slice(1)} de la cible</div>)}
      {!p.roles.length && (p.chemin.length ? (
        <ol className="space-y-0.5">{p.chemin.map((s: any, i: number) => <li key={i}>{s.de} <span className="text-slate-500">{s.lien}</span> {s.vers}</li>)}</ol>
      ) : <span className="text-slate-500">Présent, sans chemin établi</span>)}
      {p.naissance && <div className="text-slate-500">{p.naissance === "?" ? "naissance non publiée" : `né(e) en ${p.naissance}`}</div>}
    </div>
  );
}

function Grid({ title, hint, items, targets, name, cell }: { title: string; hint?: string; items: any[]; targets: any[]; name: (x: any) => React.ReactNode; cell: (p: any, t: any) => React.ReactNode }) {
  const [all, setAll] = useState(false);
  if (!items.length) return null;
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-semibold">{title} <span className="text-sm font-normal text-slate-500">({items.length})</span></h2>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
      <div className="card overflow-x-auto">
        <table className="w-full table-fixed" style={{ minWidth: 220 + 200 * targets.length }}>
          <thead><tr><th className="th w-56"></th>{targets.map((t) => <th key={t.id} className="th">{t.label}</th>)}</tr></thead>
          <tbody>
            {(all ? items : items.slice(0, 20)).map((x, i) => (
              <tr key={i} className="align-top">
                <td className="td text-sm">{name(x)}</td>
                {targets.map((t) => <td key={t.id} className={`td break-words text-xs ${x.presence[t.id] ? "" : "bg-slate-50"}`}>{cell(x.presence[t.id], t)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {items.length > 20 && !all && <button className="text-sm text-teal-700 underline" onClick={() => setAll(true)}>Tout afficher</button>}
    </section>
  );
}

function Sources({ list }: { list: any[] }) {
  return <>{list.slice(0, 2).map((s, i) => (s.pdf || s.url) && (
    <a key={i} className="mr-2 text-teal-700 underline" href={s.pdf ? apiFile(s.pdf) : s.url} target="_blank" rel="noreferrer">{s.nom}{s.page ? `, page ${s.page}` : ""}{s.consulte_le ? ` (${dateFr(s.consulte_le)})` : ""}</a>
  ))}</>;
}

function Result({ data }: { data: any }) {
  const t = data.cibles;
  const first = (x: any) => Object.values(x.presence)[0] as any;
  const label = (id: string) => t.find((x: any) => x.id === id)?.label;
  const hits = (p: any) => p.personnes + p.societes + p.adresses + p.commissaires + p.acheteurs;
  const rows: [string, (x: any) => React.ReactNode][] = [
    ["SIREN", (x) => x.siren || "n.c."], ["Score de risque", (x) => (x.score == null ? "n.c." : `${x.score}/100`)],
    ["État", (x) => (x.etat === "C" ? "Cessée" : x.etat === "A" ? "Active" : "n.c.")], ["Création", (x) => (x.creation ? dateFr(x.creation) : "n.c.")], ["Siège", (x) => x.adresse || "n.c."],
    ["Derniers comptes", (x) => (x.exercice ? dateFr(x.exercice) : "Aucun publié")], ["Chiffre d'affaires", (x) => euros(x.chiffre_d_affaires)], ["Résultat net", (x) => euros(x.resultat_net)],
  ];
  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm"><strong>{data.verdict}</strong>
        <div className="mt-1 text-xs text-slate-500">Un point commun n&apos;a rien d&apos;irrégulier en soi. Seules les données déjà collectées sont comparées.</div>
      </div>
      <section className="card overflow-x-auto">
        <table className="w-full table-fixed" style={{ minWidth: 220 + 200 * t.length }}>
          <thead><tr><th className="th w-56"></th>{t.map((x: any) => <th key={x.id} className="th"><Link className="hover:underline" href={`/investigations/${x.id}`}>{x.label}</Link></th>)}</tr></thead>
          <tbody>{rows.map(([k, f]) => <tr key={k}><td className="td text-sm text-slate-500">{k}</td>{t.map((x: any) => <td key={x.id} className="td break-words text-sm">{f(x)}</td>)}</tr>)}</tbody>
        </table>
      </section>
      {t.length > 2 && (
        <section className="space-y-2">
          <h2 className="text-lg font-semibold">Points communs deux à deux</h2>
          <div className="card overflow-x-auto">
            <table className="w-full">
              <thead><tr><th className="th">Paire</th><th className="th">Personnes</th><th className="th">Sociétés</th><th className="th">Adresses</th><th className="th">Commissaires aux comptes</th><th className="th">Acheteurs publics</th></tr></thead>
              <tbody>
                {[...data.paires].sort((a, b) => hits(b) - hits(a)).map((p: any) => (
                  <tr key={p.a + p.b}><td className="td text-sm">{label(p.a)} et {label(p.b)}</td>
                    {[p.personnes, p.societes, p.adresses, p.commissaires, p.acheteurs].map((n, i) => <td key={i} className={`td tabular-nums ${n ? "font-semibold" : "text-slate-400"}`}>{n}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <Grid title="Personnes communes" hint="Même nom, même prénom et même mois de naissance. Les dirigeants des cibles sont en tête." items={data.personnes_communes} targets={t}
        name={(x) => <><EntLink e={first(x)} /><div className="text-xs text-slate-500">né(e) en {x.naissance}</div></>} cell={(p, x) => <Place p={p} target={x.label} />} />
      <Grid title="Sociétés communes" hint="Même SIREN dans plusieurs réseaux." items={data.societes_communes} targets={t}
        name={(x) => <><EntLink e={first(x)} /><div className="text-xs text-slate-500">SIREN {x.siren}{x.est_une_cible ? ", cible comparée" : ""}</div></>} cell={(p, x) => <Place p={p} target={x.label} />} />
      <Grid title="Adresses de siège partagées" items={data.adresses_communes} targets={t} name={(x) => <span className="font-medium">{x.adresse}</span>}
        cell={(p) => (p ? p.map((e: any, j: number) => <div key={j}><EntLink e={e} />{e.is_root ? " (cible)" : ""}</div>) : <span className="text-slate-400">Absente</span>)} />
      <Grid title="Commissaires aux comptes communs" hint="Lien professionnel courant, surtout pour les grands cabinets." items={data.commissaires_communs} targets={t}
        name={(x) => <EntLink e={first(x)} />} cell={(p, x) => <Place p={p} target={x.label} />} />
      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Flux financiers entre ces sociétés <span className="text-sm font-normal text-slate-500">({data.flux.length})</span></h2>
        <p className="text-xs text-slate-500">Marchés, sous-traitances déclarées, et cessions, loyers ou conventions cités dans un acte lu. Les factures et loyers entre sociétés ne sont pas publics.</p>
        {data.flux.length ? (
          <div className="card divide-y divide-slate-100">
            {data.flux.map((f: any, i: number) => (
              <div key={i} className="p-3 text-sm">
                <span className="font-medium">{f.de}</span> → <span className="font-medium">{f.vers}</span> : {f.nature}
                {f.montant != null && <span className="tabular-nums"> ({euros(f.montant)})</span>}{f.annee ? `, ${f.annee}` : ""}
                <div className="text-xs"><Sources list={f.sources} /></div>
              </div>
            ))}
          </div>
        ) : <p className="text-sm text-slate-500">Aucun flux publié ou lu dans un acte.</p>}
      </section>
      <Grid title="Acheteurs publics communs" hint="Payées par le même acheteur. Indice faible : un gros acheteur a des centaines de fournisseurs." items={data.acheteurs_communs} targets={t}
        name={(x) => <span className="font-medium">{x.label}</span>}
        cell={(p) => (p ? p.slice(0, 4).map((x: any, j: number) => <div key={j}>{x.cible ? "" : `${x.beneficiaire} : `}{x.role}</div>) : <span className="text-slate-400">Absent</span>)} />
      <Grid title="Homonymes possibles à vérifier" hint="Mêmes nom et prénom, mais une date de naissance manque : il peut s'agir de personnes différentes." items={data.homonymes_possibles} targets={t}
        name={(x) => <EntLink e={first(x)} />} cell={(p, x) => <Place p={p} target={x.label} />} />
    </div>
  );
}
