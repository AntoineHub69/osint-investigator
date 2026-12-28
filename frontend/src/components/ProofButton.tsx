"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ExternalLink, FileSearch, X } from "lucide-react";
import { api, apiFile } from "@/lib/api";

const stamp = (v?: string | null) => {
  if (!v) return null;
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return v.length > 10 ? d.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) : d.toLocaleDateString("fr-FR");
};

/** « Voir la preuve » : l'extrait, la ligne de comptes ou l'annonce qui a déclenché la règle, et la source horodatée. */
export default function ProofButton({ flag, invId }: { flag: any; invId: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    dialog.current?.showModal();
    setError(null);
    api(`/api/investigations/${invId}/red-flags/${flag.id}/preuve`).then(setData).catch((e) => setError(e.message));
  }, [open, invId, flag.id]);

  if (!flag.evidence?.length && !flag.source_ids?.length) return null;
  return (
    <>
      <button className="mt-2 inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:border-teal-600 hover:text-teal-700"
        onClick={() => setOpen(true)}>
        <FileSearch className="h-3.5 w-3.5" /> Voir la preuve
      </button>
      {open && (
        <dialog ref={dialog} onClose={() => setOpen(false)} onClick={(e) => e.target === dialog.current && dialog.current?.close()}
          aria-label={`Preuve : ${flag.title}`} className="m-auto max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-lg p-0 shadow-xl backdrop:bg-slate-900/50">
          <div className="space-y-4 p-5">
            <div className="flex items-start justify-between gap-3">
              <h2 className="font-semibold">{flag.title}</h2>
              <button onClick={() => dialog.current?.close()} aria-label="Fermer" className="text-slate-500 hover:text-slate-900"><X className="h-5 w-5" /></button>
            </div>
            {flag.rule && <p className="text-sm text-slate-600"><b>Règle :</b> {flag.rule}</p>}
            {error && <p className="text-sm text-red-700">{error}</p>}
            {!data && !error && <p className="text-sm text-slate-500">Chargement…</p>}
            {data?.elements.map((x: any, i: number) => <Element key={i} x={x} />)}
            {data && data.total > data.elements.length && <p className="text-xs text-slate-500">Et {data.total - data.elements.length} autre(s) élément(s) du même type.</p>}
            {data?.sources.length > 0 && (
              <div className="border-t border-slate-200 pt-3">
                <h3 className="text-sm font-medium">Sources consultées</h3>
                <ul className="mt-1 space-y-1 text-xs text-slate-600">
                  {data.sources.map((s: any) => (
                    <li key={s.id}>
                      <a href={s.url} target="_blank" rel="noreferrer" className="text-teal-700 underline">{s.nom}</a>, le {stamp(s.consulte_le)}
                      {s.sha256 && <span className="block break-all font-mono text-[10px] text-slate-400">SHA-256 de la réponse : {s.sha256}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </dialog>
      )}
    </>
  );
}

function Element({ x }: { x: any }) {
  return (
    <div className="rounded border border-slate-200 p-3 text-sm">
      {x.document && <div className="font-medium">{x.document}{x.page ? `, page ${x.page}` : ""}</div>}
      {x.extrait && <blockquote className="my-1 border-l-4 border-amber-400 bg-amber-50 px-3 py-2 text-slate-800">{x.extrait}</blockquote>}
      {x.lignes.length > 0 && (
        <dl className="grid grid-cols-[minmax(8rem,auto)_1fr] gap-x-3 gap-y-0.5">
          {x.lignes.map(([k, v]: [string, string]) => (
            <div key={k} className="contents"><dt className="text-slate-500">{k}</dt><dd className="break-words">{v}</dd></div>
          ))}
        </dl>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        {x.pdf && <a href={apiFile(x.pdf)} target="_blank" rel="noreferrer" className="font-medium text-teal-700 underline">Ouvrir le document{x.page ? ` à la page ${x.page}` : ""}</a>}
        {x.url && !x.pdf && <a href={x.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-teal-700 underline">Ouvrir la source <ExternalLink className="h-3 w-3" /></a>}
        {x.dossier && <Link href={`/investigations/${x.dossier}`} className="text-teal-700 underline">Ouvrir l&apos;autre dossier</Link>}
        {x.consulte_le && <span className="text-slate-500">Consulté le {stamp(x.consulte_le)}</span>}
      </div>
    </div>
  );
}
