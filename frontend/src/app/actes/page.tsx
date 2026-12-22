"use client";
import { Suspense, useState } from "react";
import useSWR from "swr";
import { useRouter, useSearchParams } from "next/navigation";
import { FileSearch } from "lucide-react";
import { fetcher } from "@/lib/api";
import { CitationRow } from "@/components/ActCitations";

export default function Page() {
  return (
    <Suspense fallback={<div className="p-8 text-slate-500">Chargement…</div>}>
      <Citations />
    </Suspense>
  );
}

function Citations() {
  const router = useRouter();
  const q = useSearchParams().get("q") || "";
  const [input, setInput] = useState(q);
  const { data, error } = useSWR<any>(q.length >= 2 ? `/api/actes/citations?q=${encodeURIComponent(q)}` : null, fetcher);
  const count = data?.resultats.length || 0;
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold"><FileSearch className="h-6 w-6" /> Actes lus</h1>
        <p className="mt-1 text-sm text-slate-500">
          Retrouvez les actes qui citent une société ou une personne. La recherche porte sur les documents déjà lus par vos investigations,
          pas sur tout le registre : elle s'enrichit à chaque nouvelle investigation.
        </p>
      </div>
      <form className="card flex flex-col gap-2 p-4 md:flex-row" onSubmit={(e) => { e.preventDefault(); const v = input.trim(); if (v.length >= 2) router.replace(`/actes?q=${encodeURIComponent(v)}`); }}>
        <input className="input flex-1" aria-label="SIREN, société ou personne" placeholder="SIREN, nom de société ou de personne" value={input} onChange={(e) => setInput(e.target.value)} />
        <button className="btn-primary" type="submit">Rechercher</button>
      </form>
      {error && <p className="text-sm text-red-700">Recherche impossible : {error.message}</p>}
      {q && !data && !error && <p className="text-sm text-slate-500">Recherche…</p>}
      {data && (
        <div className="card p-5">
          <p className="text-xs text-slate-500">
            {count} citation(s){data.tronque ? " (premières affichées, précisez la recherche)" : ""} · index : {data.index.documents} document(s), {data.index.citations} citation(s)
          </p>
          {count ? <ul className="mt-2 divide-y divide-slate-100">{data.resultats.map((c: any) => <CitationRow key={c.id} c={c} />)}</ul>
            : <p className="mt-2 text-sm text-slate-600">Aucun acte lu ne cite « {q} ». Lancez une investigation sur une société liée pour que ses actes soient lus.</p>}
        </div>
      )}
    </div>
  );
}
