"use client";
import { Suspense, useState } from "react";
import useSWR from "swr";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { GitCompare, Loader2 } from "lucide-react";
import { fetcher } from "@/lib/api";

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
  const [a, setA] = useState(search.get("a") || "");
  const [b, setB] = useState(search.get("b") || "");
  const { data: invs } = useSWR<any[]>("/api/investigations", fetcher);
  const qa = search.get("a"), qb = search.get("b");
  const { data, error, isLoading } = useSWR<any>(qa && qb ? `/api/compare?a=${qa}&b=${qb}` : null, fetcher);
  const done = (invs || []).filter((i) => i.status === "done" || i.status === "stopped");

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Comparer deux investigations</h1>
        <p className="mt-1 text-sm text-slate-500">
          Recherche des liens cachés entre deux réseaux : sociétés communes, dirigeants communs (même nom, prénom et mois de naissance),
          homonymes à vérifier et adresses de siège partagées. Pour chaque lien, le chemin qui le relie à chacune des deux cibles est affiché.
        </p>
      </div>
      <form className="card flex flex-col gap-3 p-4 md:flex-row md:items-end"
        onSubmit={(e) => { e.preventDefault(); if (a && b) router.replace(`/comparer?a=${a}&b=${b}`); }}>
        {[["Investigation A", a, setA], ["Investigation B", b, setB]].map(([label, value, set]: any) => (
          <label key={label} className="flex-1 text-sm">
            <span className="mb-1 block text-slate-600">{label}</span>
            <select className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2" value={value} onChange={(e) => set(e.target.value)}>
              <option value="">Choisir…</option>
              {done.map((i) => <option key={i.id} value={i.id}>{i.title} ({i.counts?.entities ?? "?"} entités)</option>)}
            </select>
          </label>
        ))}
        <button className="btn-primary" disabled={!a || !b || a === b}><GitCompare className="h-4 w-4" /> Comparer</button>
      </form>
      {a && b && a === b && <p className="text-sm text-amber-700">Choisissez deux investigations différentes.</p>}
      {isLoading && <div className="flex items-center gap-2 text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Comparaison…</div>}
      {error && <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{String(error.message || error)}</div>}
      {data && <Result data={data} />}
    </div>
  );
}

function Path({ steps }: { steps: any[] }) {
  if (!steps?.length) return <span className="text-slate-400">cible elle-même</span>;
  return (
    <ol className="space-y-0.5">
      {steps.map((s, i) => (
        <li key={i}><span className="font-medium">{s.de}</span> <span className="text-slate-500">{s.lien}</span> <span className="font-medium">{s.vers}</span></li>
      ))}
    </ol>
  );
}

function EntLink({ e }: { e: any }) {
  return <Link className="font-medium hover:underline" href={`/investigations/${e.investigation_id}/entities/${e.id}`}>{e.label}</Link>;
}

function Section({ title, hint, items, render }: { title: string; hint?: string; items: any[]; render: (x: any, i: number) => React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-semibold">{title} <span className="text-sm font-normal text-slate-500">({items.length})</span></h2>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
      {items.length ? <div className="card divide-y divide-slate-100">{items.map(render)}</div> : <p className="text-sm text-slate-500">Aucun.</p>}
    </section>
  );
}

function Result({ data }: { data: any }) {
  const twoPaths = (x: any) => (
    <div className="mt-2 grid gap-3 text-xs md:grid-cols-2">
      <div><div className="mb-1 font-semibold text-slate-600">Côté {data.a.root || data.a.title}</div><Path steps={x.chemin_a} /></div>
      <div><div className="mb-1 font-semibold text-slate-600">Côté {data.b.root || data.b.title}</div><Path steps={x.chemin_b} /></div>
    </div>
  );
  return (
    <div className="space-y-6">
      <div className={`rounded-lg border px-4 py-3 text-sm ${data.score ? "border-amber-200 bg-amber-50 text-amber-900" : "border-slate-200 bg-white text-slate-700"}`}>
        <strong>{data.verdict}</strong>
        <div className="mt-1 text-xs">A : {data.a.root || data.a.title} ({data.a.entites} entités) · B : {data.b.root || data.b.title} ({data.b.entites} entités)</div>
      </div>
      <Section title="Personnes communes" hint="Même nom, même prénom et même mois de naissance : identité forte." items={data.personnes_communes}
        render={(x, i) => (
          <div key={i} className="p-4 text-sm">
            <div><EntLink e={x.a} /> <span className="text-xs text-slate-500">né(e) en {x.naissance_a}</span></div>
            {twoPaths(x)}
          </div>
        )} />
      <Section title="Sociétés communes" hint="Même SIREN dans les deux réseaux." items={data.societes_communes}
        render={(x, i) => (
          <div key={i} className="p-4 text-sm">
            <div><EntLink e={x.a} /> <span className="text-xs text-slate-500">SIREN {x.siren}</span>
              {x.lien_faible && <span className="badge ml-2 bg-slate-100 text-slate-600">Lien faible : {x.lien_faible}</span>}</div>
            {twoPaths(x)}
          </div>
        )} />
      <Section title="Adresses de siège communes" items={data.adresses_communes}
        render={(x, i) => (
          <div key={i} className="p-4 text-sm">
            <div className="font-medium">{x.adresse}</div>
            <div className="mt-1 grid gap-2 text-xs md:grid-cols-2">
              <div>A : {x.a.map((e: any, j: number) => <span key={j}>{j ? ", " : ""}<EntLink e={e} /></span>)}</div>
              <div>B : {x.b.map((e: any, j: number) => <span key={j}>{j ? ", " : ""}<EntLink e={e} /></span>)}</div>
            </div>
          </div>
        )} />
      <Section title="Homonymes possibles à vérifier" hint="Mêmes nom et prénom, mais la date de naissance manque d'un côté : il peut s'agir de deux personnes différentes."
        items={data.homonymes_possibles}
        render={(x, i) => (
          <div key={i} className="p-4 text-sm">
            <div><EntLink e={x.a} /> <span className="text-xs text-slate-500">naissance A : {x.naissance_a} · B : {x.naissance_b}</span></div>
            {twoPaths(x)}
          </div>
        )} />
    </div>
  );
}
