"use client";
import { Suspense, useState } from "react";
import useSWR from "swr";
import { useRouter, useSearchParams } from "next/navigation";
import { History } from "lucide-react";
import { fetcher, SEVERITY } from "@/lib/api";
import { ChangeRow, CHANGE_KIND } from "@/components/ChangesPanel";

export default function Page() {
  return (
    <Suspense fallback={<div className="p-8 text-slate-500">Chargement…</div>}>
      <Journal />
    </Suspense>
  );
}

function Journal() {
  const search = useSearchParams();
  const router = useRouter();
  const siren = search.get("siren") || "";
  const kind = search.get("kind") || "";
  const severity = search.get("severity") || "";
  const [sirenInput, setSirenInput] = useState(siren);
  const qs = new URLSearchParams(Object.entries({ siren, kind, severity }).filter(([, v]) => v)).toString();
  const { data: changes } = useSWR<any[]>(`/api/changes${qs ? `?${qs}` : ""}`, fetcher);
  const set = (k: string, v: string) => {
    const p = new URLSearchParams(search.toString());
    if (v) p.set(k, v); else p.delete(k);
    router.replace(`/changements${p.toString() ? `?${p}` : ""}`, { scroll: false });
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold"><History className="h-6 w-6" /> Journal des changements</h1>
        <p className="mt-1 text-sm text-slate-500">
          Changements relevés entre deux passages sur une même société, qu'ils viennent d'une investigation ou d'une vérification de surveillance :
          dirigeants, capital, siège, procédure collective, comptes déposés, radiation, dénomination, forme juridique, activité et état administratif.
          Les sociétés surveillées reçoivent aussi une alerte.
        </p>
      </div>
      <div className="card flex flex-col gap-2 p-4 md:flex-row">
        <input className="input md:w-48" placeholder="SIREN" value={sirenInput} maxLength={9} inputMode="numeric"
          onChange={(e) => { const v = e.target.value.replace(/\D/g, ""); setSirenInput(v); if (!v || v.length === 9) set("siren", v); }} />
        <select className="input md:w-56" value={kind} onChange={(e) => set("kind", e.target.value)}>
          <option value="">Tous les types</option>
          {Object.entries(CHANGE_KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
        <select className="input md:w-48" value={severity} onChange={(e) => set("severity", e.target.value)}>
          <option value="">Toutes les gravités</option>
          {Object.entries(SEVERITY).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select>
        {(siren || kind || severity) && <button className="btn-ghost text-sm" onClick={() => { setSirenInput(""); router.replace("/changements"); }}>Effacer les filtres</button>}
      </div>
      <div className="card divide-y divide-slate-100">
        {!changes && <p className="p-4 text-sm text-slate-500">Chargement…</p>}
        {changes?.map((c) => <ChangeRow key={c.id} c={c} showCompany />)}
        {changes && !changes.length && (
          <p className="p-4 text-sm text-slate-500">
            Aucun changement relevé{siren ? ` pour le SIREN ${siren}` : ""}. Une société entre dans l'historique à sa première investigation ou vérification ;
            les changements apparaissent aux passages suivants.
          </p>
        )}
      </div>
    </div>
  );
}
