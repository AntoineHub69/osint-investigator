"use client";
import { useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { QUALIF, dateFr } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";

/** Presse et web : ce qui est déjà paru sur chaque cible (entreprise, SIREN, dirigeants ou personne étudiée).
 *  Les articles rattachés à la cible, ceux au nom exact à vérifier et les homonymes possibles sont présentés séparément. */
const GROUPS = [
  ["faible", "Rattachés à la cible", "Nom exact dans le titre, avec une société, un dirigeant ou le SIREN liés.", "border-emerald-200 bg-emerald-50/40"],
  ["moyen", "Nom exact, à vérifier", "Même nom dans le titre, sans élément qui confirme qu'il s'agit de la même personne ou société.", "border-amber-200 bg-amber-50/40"],
  ["eleve", "Non vérifiés : homonymes possibles", "Le nom complet n'apparaît pas dans le titre. Rien ne rattache ces articles à la cible sans les lire.", "border-slate-200 bg-slate-50"],
] as const;

export default function PressPanel({ data, invId }: { data: any; invId: string }) {
  if (!data) return <p className="text-sm text-slate-500">Chargement…</p>;
  if (!data.cibles?.length)
    return <p className="text-sm text-slate-500">Aucune recherche presse pour cette investigation (option désactivée ou investigation antérieure à cette fonction).</p>;
  return (
    <div className="space-y-6">
      <p className="text-sm text-slate-600">
        Articles déjà parus, trouvés dans Google Actualités (plusieurs années d'archives) et GDELT (trois derniers mois), classés par pertinence.
        Un article est une <b>mention médiatique</b> : il n'établit aucun fait et ne vaut ni décision ni condamnation.
      </p>
      {data.cibles.map((t: any) => <Target key={t.entity_id} t={t} invId={invId} />)}
    </div>
  );
}

function Target({ t, invId }: { t: any; invId: string }) {
  const [showAll, setShowAll] = useState(false);
  const n = t.faible.length + t.moyen.length + t.eleve.length;
  return (
    <section className="card p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-semibold">
          {t.label}
          <span className="ml-2 text-xs font-normal text-slate-500">
            {t.kind === "company" ? "société" : "personne"}{t.is_root ? " · cible" : ""} · {n} article(s)
          </span>
        </h3>
        {t.recherches_web?.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <Search className="h-3.5 w-3.5 text-slate-400" />
            <span className="text-slate-500">Sur le web :</span>
            {t.recherches_web.map((l: any) => (
              <a key={l.label} href={l.url} target="_blank" rel="noreferrer" className="badge bg-slate-100 text-slate-700 hover:bg-slate-200">{l.label}</a>
            ))}
          </div>
        )}
      </div>
      {n === 0 && <p className="mt-3 text-sm text-slate-500">Aucun article trouvé dans les sources de presse ouvertes.</p>}
      <div className="mt-4 space-y-4">
        {GROUPS.map(([k, title, help, cls]) => {
          const items: any[] = t[k];
          if (!items.length) return null;
          const shown = k === "eleve" && !showAll ? items.slice(0, 5) : items;
          return (
            <div key={k} className={`rounded-lg border p-3 ${cls}`}>
              <div className="text-sm font-medium">{title} <span className="font-normal text-slate-500">({items.length})</span></div>
              <div className="mb-2 text-xs text-slate-500">{help}</div>
              <ul className="divide-y divide-slate-200/70">
                {shown.map((d) => <Article key={d.id} d={d} invId={invId} />)}
              </ul>
              {k === "eleve" && items.length > 5 && (
                <button className="mt-2 text-xs text-teal-700 hover:underline" onClick={() => setShowAll(!showAll)}>
                  {showAll ? "Réduire" : `Afficher les ${items.length - 5} autres`}
                </button>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function Article({ d, invId }: { d: any; invId: string }) {
  const data = d.data || {};
  const neg = d.qualification === "mention_mediatique";
  return (
    <li className="flex gap-3 py-2">
      <div className="w-10 shrink-0 pt-0.5 text-right text-xs font-semibold tabular-nums text-slate-500" title="Score de pertinence (0-100)">{data.score ?? "—"}</div>
      <div className="min-w-0 flex-1">
        <a href={d.url} target="_blank" rel="noreferrer" className="text-sm font-medium hover:underline">
          {d.title} <ExternalLink className="inline h-3 w-3 text-slate-400" />
        </a>
        <div className="text-xs text-slate-500">
          {data.media_url ? <a href={data.media_url} target="_blank" rel="noreferrer" className="hover:underline">{d.publisher}</a> : d.publisher}
          {" · "}{dateFr(d.date)}
          {data.sources?.length ? ` · via ${data.sources.map((s: string) => (s === "google_news" ? "Google Actualités" : "GDELT")).join(", ")}` : ""}
          <SourceRefs ids={data.source_ids || (d.source_id ? [d.source_id] : [])} invId={invId} />
        </div>
        {data.motifs?.length > 0 && <div className="text-xs text-slate-600">{data.motifs.join(" · ")}</div>}
      </div>
      {neg && <span className="badge h-fit shrink-0 bg-amber-50 text-amber-800">{QUALIF[d.qualification]}</span>}
    </li>
  );
}
