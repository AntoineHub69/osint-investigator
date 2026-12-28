"use client";
import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { dateFr } from "@/lib/api";

/** Autres dossiers reliés à celui-ci par une société ou une personne commune que ni l'un ni l'autre ne montre seul. */
export default function BridgesPanel({ ponts }: { ponts?: any[] }) {
  if (!ponts?.length) return null;
  return (
    <section className="card border-blue-200 p-5">
      <h2 className="font-semibold">Liens avec d'autres dossiers ({ponts.length})</h2>
      <p className="text-xs text-slate-500">
        Rapprochement par SIREN, ou par nom et mois de naissance. Un dirigeant ou un associé commun n'a rien d'irrégulier en soi.
      </p>
      <ul className="mt-2 divide-y divide-slate-100">
        {ponts.map((p) => (
          <li key={p.dossier} className="py-3 text-sm">
            <Link href={`/investigations/${p.dossier}`} className="font-medium text-teal-700 hover:underline">{p.cible}</Link>
            <span className="text-xs text-slate-500"> SIREN {p.siren}</span>
            <span className="text-slate-700"> · relié par {[p.commun, ...(p.autres_communs || [])].join(", ")}</span>
            <ul className="mt-1 space-y-0.5 text-xs text-slate-600">
              {p.chemin.map((k: any, i: number) => (
                <li key={i}>
                  {k.de} → {k.vers} : {k.lien}
                  {k.pourcentage != null && ` (${k.pourcentage} %)`}
                  {k.document && `, ${k.document}`}
                  {k.source && (
                    <a href={k.source} target="_blank" rel="noreferrer" className="ml-1 inline-flex items-center gap-0.5 text-teal-700 hover:underline">
                      source{k.consulte_le && ` du ${dateFr(k.consulte_le)}`} <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}
