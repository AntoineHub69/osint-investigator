"use client";
import { LegalRefs } from "@/components/Blocks";

/** Synthèse structurée : chaque ligne vient d'un signal, chaque article de la table de textes vérifiés. */
export default function ExecutiveSummary({ data }: { data: any }) {
  if (!data?.faits?.length) return null;
  const none = <p className="text-slate-500">Rien de relevé.</p>;
  return (
    <div className="mt-4 space-y-4 border-t border-slate-200 pt-4 text-sm text-slate-700">
      <div>
        <h3 className="font-medium text-slate-900">Faits marquants</h3>
        <ul className="list-disc pl-5">{data.faits.map((x: any) => <li key={x.flag_id}>{x.texte}</li>)}</ul>
      </div>
      <div>
        <h3 className="font-medium text-slate-900">Montages détectés</h3>
        {data.montages.length ? (
          <ul className="list-disc pl-5">{data.montages.map((m: any) => <li key={m.nom}><b>{m.nom}</b> : {m.indices.map((i: any) => i.texte).join(" ; ")}</li>)}</ul>
        ) : none}
      </div>
      <div>
        <h3 className="font-medium text-slate-900">Qualifications juridiques possibles</h3>
        {data.qualifications.length ? (
          <>
            <ul className="space-y-2">
              {data.qualifications.map((q: any) => (
                <li key={q.nom}><b>{q.nom}</b>, à vérifier : {q.indices.map((i: any) => i.texte).join(" ; ")}<LegalRefs refs={q.textes} /></li>
              ))}
            </ul>
            <p className="mt-1 text-xs text-slate-500">{data.avertissement}</p>
          </>
        ) : none}
      </div>
      {data.pistes.length > 0 && (
        <div>
          <h3 className="font-medium text-slate-900">Pistes à mener à la main</h3>
          <ul className="list-disc pl-5">{data.pistes.map((x: any) => <li key={x.flag_id}>{x.texte} <span className="text-xs text-slate-500">({x.motif})</span></li>)}</ul>
        </div>
      )}
    </div>
  );
}
