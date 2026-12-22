"use client";
import { apiFile, dateFr } from "@/lib/api";

export function CitationRow({ c }: { c: any }) {
  const doubt = c.statut !== "lu" ? "lecture à vérifier" : c.certain === false || c.rapprochement === "nom" ? "même nom, identité à vérifier" : "";
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5 text-sm">
      <span className="min-w-0">
        <span className="font-medium">{c.label}</span>
        {c.siren && <span className="text-xs text-slate-500"> SIREN {c.siren}</span>}
        <span className="text-slate-600"> · {c.role}</span>
        {doubt && <span className="badge ml-2 bg-amber-100 text-amber-800">{doubt}</span>}
        <span className="block text-xs text-slate-500">Acte de {c.societe}{c.siren_societe ? ` (${c.siren_societe})` : ""}</span>
      </span>
      <a href={apiFile(c.pdf)} target="_blank" rel="noreferrer" className="text-xs text-blue-700 hover:underline">
        {c.document}{c.date_document ? `, ${dateFr(c.date_document)}` : ""}{c.page ? `, p. ${c.page}` : ""}
      </a>
    </li>
  );
}

/** Sociétés et personnes du réseau citées dans des actes lus lors d'autres investigations. */
export function ActCrossings({ items }: { items?: any[] }) {
  if (!items?.length) return null;
  return (
    <div className="card border-blue-200 p-5">
      <h3 className="text-sm font-semibold">Cités dans des actes lus lors d'autres investigations</h3>
      <p className="text-xs text-slate-500">Un même SIREN, ou un même nom avec le même mois de naissance, crée un lien dans la cartographie. Un nom seul est seulement signalé.</p>
      <ul className="mt-2 divide-y divide-slate-100">{items.map((c) => <CitationRow key={c.id} c={c} />)}</ul>
    </div>
  );
}
