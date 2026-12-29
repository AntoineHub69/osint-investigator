import { ExternalLink, Info, Search } from "lucide-react";
import { SourceRefs } from "@/components/Blocks";

/** Noms du dossier retrouvés dans les fuites publiées par l'ICIJ. Un nom identique n'est jamais présenté comme une identité établie. */
export default function OffshorePanel({ data, invId }: { data: any; invId: string }) {
  if (!data)
    return <div className="card p-5 text-sm text-slate-500">Recherche non effectuée pour cette investigation (antérieure à cette fonction) : relancez l'investigation.</div>;
  const down = data.statut === "inaccessible";
  const linked = data.correspondances.filter((x: any) => x.lien_france);
  const others = data.correspondances.filter((x: any) => !x.lien_france);
  return (
    <div className="space-y-6">
      <section className="card border-amber-200 bg-amber-50/50 p-5">
        <div className="flex gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
          <div className="space-y-2 text-sm">
            <p className="font-medium">
              {down ? "Rien n'a été vérifié" : data.statut === "sans_objet" ? "Aucun nom à rechercher"
                : `${data.societes + data.personnes} noms recherchés, ${linked.length} à vérifier`}
              <SourceRefs ids={data.source_id ? [data.source_id] : []} invId={invId} />
            </p>
            {data.erreur && <p className={down ? "text-red-700" : "text-amber-800"}>{data.erreur}</p>}
            <p className="text-slate-700">{data.avertissement}</p>
          </div>
        </div>
      </section>

      {!down && <Group title="Liés à la France, à vérifier" help="Nom identique et fiche rattachée à la France." items={linked} invId={invId} empty="Aucune fiche liée à la France ne porte un nom du dossier." />}
      {others.length > 0 && <Group title="Homonymes possibles" help="Nom identique, mais aucun lien établi avec la France. Sans effet sur le score." items={others} invId={invId} />}

      <section className="card p-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Search className="h-4 w-4 text-slate-400" /> Chercher la cible vous-même :
          {data.liens.map((l: any) => (
            <a key={l.label} href={l.url} target="_blank" rel="noreferrer" className="badge bg-slate-100 text-slate-700 hover:bg-slate-200">{l.label}</a>
          ))}
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Source : International Consortium of Investigative Journalists (ICIJ), Offshore Leaks Database, licences ODbL et CC BY-SA 3.0.
        </p>
      </section>
    </div>
  );
}

function Group({ title, help, items, invId, empty }: { title: string; help: string; items: any[]; invId: string; empty?: string }) {
  return (
    <section className="space-y-3">
      <div><h3 className="text-base font-semibold">{title} <span className="text-sm font-normal text-slate-500">({items.length})</span></h3>
        <p className="text-xs text-slate-500">{items.length ? help : empty}</p></div>
      {items.map((x) => (
        <div key={x.entity_id + x.id} className="card p-4 text-sm">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <a href={x.url} target="_blank" rel="noreferrer" className="font-medium hover:underline">{x.nom} <ExternalLink className="inline h-3 w-3 text-slate-400" /></a>
            {x.enquete && <span className="badge bg-slate-100 text-slate-700">{x.enquete}</span>}
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Même nom que <b>{x.entite}</b> dans le dossier <SourceRefs ids={x.source_id ? [x.source_id] : []} invId={invId} />
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {[x.type, x.pays?.length ? `pays ${x.pays.join(", ")}` : "pays non précisé", x.juridiction && `juridiction ${x.juridiction}`,
              x.creation && `créée le ${x.creation}`, x.statut].filter(Boolean).join(" · ")}
          </div>
          {(x.donnees_jusqu_au || x.note) && <div className="mt-1 text-xs text-slate-500">{x.donnees_jusqu_au} {x.note}</div>}
        </div>
      ))}
    </section>
  );
}
