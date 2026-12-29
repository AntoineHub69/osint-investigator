import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { eur, pct } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";

const LEVEL: Record<string, { cls: string; Icon: any }> = {
  attention: { cls: "text-amber-700", Icon: AlertTriangle },
  favorable: { cls: "text-emerald-700", Icon: CheckCircle2 },
  neutre: { cls: "text-slate-500", Icon: Info },
};

function show(v: number | null, unite: string) {
  if (v === null || v === undefined) return "n.c.";
  if (unite === "eur") return eur(v);
  if (unite === "pct") return pct(v);
  return v.toLocaleString("fr-FR", { maximumFractionDigits: 2 });
}

/** Lecture guidée du bilan : chaque ligne dit ce qu'elle mesure, puis les constats du dernier exercice en clair. */
export default function BalancePanel({ data, invId }: { data: any; invId: string }) {
  if (!data)
    return (
      <div className="card p-4 text-sm text-slate-500">
        <h3 className="mb-1 text-sm font-semibold text-slate-900">Lire le bilan</h3>
        Lecture indisponible : elle demande les comptes détaillés de l'INPI (connecteur configuré, comptes déposés et non confidentiels).
      </div>
    );
  return (
    <section className="card">
      <div className="p-4">
        <h3 className="text-sm font-semibold">Lire le bilan <SourceRefs ids={data.source_id ? [data.source_id] : []} invId={invId} /></h3>
        <p className="mt-1 text-xs text-slate-500">
          L'actif est ce que l'entreprise possède, le passif ce qu'elle doit (à ses associés et à ses créanciers). Les deux totaux sont toujours égaux.
        </p>
        <ul className="mt-3 space-y-2">
          {data.observations.map((o: any) => {
            const l = LEVEL[o.niveau] || LEVEL.neutre;
            return <li key={o.texte} className="flex gap-2 text-sm"><l.Icon className={`mt-0.5 h-4 w-4 shrink-0 ${l.cls}`} /><span>{o.texte}</span></li>;
          })}
        </ul>
      </div>
      <div className="overflow-x-auto border-t border-slate-100">
        <table className="w-full">
          <thead>
            <tr><th className="th">Repère</th>{data.exercices.map((x: any) => <th key={x.exercice} className="th whitespace-nowrap text-right">{x.exercice}</th>)}</tr>
          </thead>
          <tbody>
            {data.lignes.map((l: any) => (
              <tr key={l.cle}>
                <td className="td min-w-64"><div>{l.libelle}</div><div className="text-xs text-slate-500">{l.aide}</div></td>
                {data.exercices.map((x: any) => <td key={x.exercice} className="td whitespace-nowrap text-right tabular-nums">{show(x[l.cle], l.unite)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="border-t border-slate-100 p-3 text-xs text-slate-500">{data.note}</p>
    </section>
  );
}
