"use client";
import Link from "next/link";
import { FileText, PenLine } from "lucide-react";
import { apiFile, dateFr } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";
import ActFacts from "@/components/ActFacts";

const LECTURE: Record<string, string> = { texte: "texte du PDF", ocr: "lecture OCR, dactylographié" };

function PdfLink({ href, page }: { href: string; page?: number }) {
  return (
    <a href={apiFile(href)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs font-medium text-blue-700 hover:underline">
      <FileText className="h-3.5 w-3.5" /> PDF d'origine{page ? `, page ${page}` : ""}
    </a>
  );
}

function DocRef({ o }: { o: any }) {
  return (
    <span className="text-xs text-slate-500">
      {o.document}{o.date_document ? ` · déposé le ${dateFr(o.date_document)}` : ""}
    </span>
  );
}

/** Actes et comptes INPI lus (texte natif ou OCR). Ce qui est manuscrit ou mal reconnu est rangé
 *  à part, « à vérifier à la main », jamais mêlé aux mentions lues. */
export default function ActsPanel({ lecture, invId }: { lecture: any; invId: string }) {
  if (!lecture) {
    return <p className="text-sm text-slate-500">Aucun acte lu pour cette investigation (identifiants INPI non configurés, ou investigation lancée avant cette fonction : relancez-la).</p>;
  }
  const societes: any[] = lecture.societes || [];
  const nbVerif = societes.reduce((n, s) => n + (s.a_verifier?.length || 0) + (s.passages_a_verifier?.length || 0), 0);
  return (
    <div className="space-y-6">
      <div className="card p-4 text-sm text-slate-600">
        Lecture automatique des actes déposés au registre (cessions, apports, augmentations de capital, statuts, procès-verbaux) et des
        comptes numérisés. Les documents scannés sont lus par reconnaissance de caractères.{" "}
        <b>Tout ce qui est manuscrit ou mal reconnu est rangé dans « À vérifier à la main »</b> : ces éléments ne sont jamais présentés
        comme des faits, ne créent aucun lien dans la cartographie et aucun signal d'alerte.
        {!lecture.ocr_disponible && <div className="mt-2 text-amber-700">Reconnaissance de caractères indisponible sur le serveur : seuls les PDF contenant du texte ont été lus.</div>}
        {lecture.budget_atteint && <div className="mt-2 text-amber-700">Budget de lecture ({lecture.budget_min} min) atteint : certains actes n'ont pas été lus. Vous pouvez les lire depuis l'onglet Documents (bouton « Lire »).</div>}
      </div>
      {!societes.length && <p className="text-sm text-slate-500">Aucun acte touchant au capital n'a été trouvé dans les dépôts consultés.</p>}
      {societes.map((s) => (
        <section key={s.siren || s.entity_id} className="space-y-4">
          <div className="flex flex-wrap items-baseline gap-2">
            <h2 className="font-semibold">
              <Link href={`/investigations/${invId}/entities/${s.entity_id}`} className="hover:underline">{s.societe}</Link>
            </h2>
            {s.siren && <span className="text-xs text-slate-500">SIREN {s.siren}</span>}
            <span className="text-xs text-slate-500">
              · {s.documents?.length || 0} document(s) lu(s){s.actes_capital != null ? ` sur ${s.actes_capital} acte(s) touchant au capital (${s.actes_disponibles} déposé(s))` : ""}
            </span>
          </div>

          <ActFacts societe={s} invId={invId} />

          <div className="card p-5">
            <h3 className="mb-1 text-sm font-semibold">Mentions de montants contre titres</h3>
            <p className="mb-3 text-xs text-slate-500">Texte du PDF ou texte dactylographié reconnu avec une bonne confiance. À rapprocher du document pour toute utilisation.</p>
            {(s.operations || []).length ? (
              <ul className="space-y-3">
                {s.operations.map((o: any, i: number) => (
                  <li key={i} className="rounded-lg border border-slate-100 p-3 text-sm">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="badge bg-slate-100 text-slate-700">{o.type_libelle}</span>
                      <span className="font-medium">{o.resume}</span>
                    </div>
                    {(o.societes_citees?.length > 0 || o.sirens_cites?.length > 0) && (
                      <div className="mt-1 text-xs text-slate-600">
                        Société citée : {[...(o.societes_citees || []), ...(o.sirens_cites || []).map((x: string) => `SIREN ${x}`)].join(", ")}
                        {o.autre_societe ? " (autre que la société déposante)" : ""}
                      </div>
                    )}
                    <blockquote className="mt-2 border-l-2 border-slate-200 pl-3 text-xs italic text-slate-600">{o.extrait}</blockquote>
                    <div className="mt-2 flex flex-wrap items-center gap-3">
                      <DocRef o={o} />
                      <span className="text-xs text-slate-400">{LECTURE[o.lecture] || o.lecture}{o.lecture === "ocr" ? ` · confiance ${o.confiance_chiffres} %` : ""}</span>
                      <PdfLink href={o.pdf} page={o.page} />
                      <SourceRefs ids={o.source_id ? [o.source_id] : []} invId={invId} />
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-xs text-slate-500">Aucune mention de montant contre titres lue avec certitude.</p>}
          </div>

          {((s.a_verifier || []).length > 0 || (s.passages_a_verifier || []).length > 0) && (
            <div className="card border-amber-300 bg-amber-50/60 p-5">
              <h3 className="mb-1 flex items-center gap-2 text-sm font-semibold text-amber-900">
                <PenLine className="h-4 w-4" /> À vérifier à la main : manuscrit ou lecture incertaine
              </h3>
              <p className="mb-3 text-xs text-amber-900/80">
                Extraits reconnus automatiquement sur des passages manuscrits ou mal numérisés. Ils peuvent être faux : ouvrez le PDF à la
                page indiquée et lisez le document vous-même. Rien ici n'est tenu pour établi.
              </p>
              <ul className="space-y-3">
                {(s.a_verifier || []).map((o: any, i: number) => (
                  <li key={`m${i}`} className="rounded-lg border border-amber-200 bg-white p-3 text-sm">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="badge bg-amber-100 text-amber-800">Lecture possible</span>
                      <span className="text-slate-800">{o.type_libelle} : {o.resume} ?</span>
                    </div>
                    <div className="mt-1 text-xs text-amber-800">{(o.raisons || []).join(" ; ")}</div>
                    {(o.societes_citees?.length > 0 || o.sirens_cites?.length > 0) && (
                      <div className="mt-1 text-xs text-slate-600">
                        Société peut-être citée : {[...(o.societes_citees || []), ...(o.sirens_cites || []).map((x: string) => `SIREN ${x}`)].join(", ")}
                      </div>
                    )}
                    <blockquote className="mt-2 border-l-2 border-amber-200 pl-3 font-mono text-xs text-slate-600">{o.extrait}</blockquote>
                    <div className="mt-2 flex flex-wrap items-center gap-3"><DocRef o={o} /><PdfLink href={o.pdf} page={o.page} /></div>
                  </li>
                ))}
                {(s.passages_a_verifier || []).map((p: any, i: number) => (
                  <li key={`p${i}`} className="rounded-lg border border-amber-200 bg-white p-3 text-sm">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="font-medium text-slate-800">Page {p.page}</span>
                      <span className="text-xs text-slate-600">
                        {p.lignes_incertaines} ligne(s) manuscrite(s) ou mal reconnue(s) sur {p.lignes}
                        {p.zones_non_lues?.length ? ` · ${p.zones_non_lues.length} zone(s) écrite(s) non lue(s) (manuscrit, signature, tampon…) en ${[...new Set(p.zones_non_lues.map((z: any) => z.position))].join(", ")} de page` : ""}
                      </span>
                    </div>
                    {(p.passages || []).map((x: any, j: number) => (
                      <div key={j} className="mt-2 text-xs">
                        {x.contexte && <div className="text-slate-500">après « {x.contexte} » :</div>}
                        <div className="font-mono text-slate-700">{x.texte}</div>
                      </div>
                    ))}
                    <div className="mt-2 flex flex-wrap items-center gap-3"><DocRef o={p} /><PdfLink href={p.pdf} page={p.page} /></div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(s.non_lus || []).length > 0 && (
            <p className="text-xs text-slate-500">Non lus (budget atteint) : {s.non_lus.map((d: any) => d.document).join(" ; ")}.</p>
          )}
        </section>
      ))}
      {nbVerif === 0 && societes.length > 0 && <p className="text-xs text-slate-500">Aucun passage manuscrit repéré dans les pages lues.</p>}
    </div>
  );
}
