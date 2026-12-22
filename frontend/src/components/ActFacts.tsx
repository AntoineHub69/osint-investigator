"use client";
import Link from "next/link";
import { PenLine, Search } from "lucide-react";
import { apiFile, dateFr } from "@/lib/api";

const num = (v: number) => v.toLocaleString("fr-FR", { maximumFractionDigits: 2 });
const cap = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);

type Row = { key: string; titre: string; detail?: string; pdf: string; page?: number; document?: string; date?: string; sure: boolean };

function Source({ r }: { r: { pdf: string; page?: number; document?: string; date?: string } }) {
  return (
    <a href={apiFile(r.pdf)} target="_blank" rel="noreferrer" className="text-xs text-blue-700 hover:underline">
      {r.document || "PDF"}{r.date ? `, ${dateFr(r.date)}` : ""}{r.page ? `, p. ${r.page}` : ""}
    </a>
  );
}

const CAA: Record<string, string> = {
  intervention: "Rapport ou désignation mentionné", dispense: "Dispense décidée par les associés", reserve: "Réserve sur la valeur retenue",
};

/** Durée d'un mandat telle que l'acte la donne. */
function term(d?: any): string {
  if (!d) return "";
  if (d.indeterminee) return "sans limitation de durée";
  return [d.nombre && `${d.nombre} ${d.unite}`, d.dernier_exercice && `jusqu'aux comptes clos le ${dateFr(d.dernier_exercice)}`].filter(Boolean).join(", ");
}

/** Regroupe les faits de tous les documents d'une société, sans répéter ce que plusieurs actes redisent. */
function collect(docs: any[], pick: (f: any) => any[], build: (x: any) => { titre: string; detail?: string }): Row[] {
  const out = new Map<string, Row>();
  docs.forEach((d) => (pick(d.faits) || []).forEach((x: any) => {
    const b = build(x);
    const page = x.page ?? x.pages?.[0];
    const key = `${b.titre}|${b.detail || ""}`.toLowerCase();
    const sure = x.statut === "lu";
    const prev = out.get(key);
    if (prev && (prev.sure || !sure)) return;
    out.set(key, { key, ...b, sure, page, pdf: `${d.pdf}${page ? `#page=${page}` : ""}`, document: d.document, date: d.date_document });
  }));
  return [...out.values()];
}

function List({ title, rows }: { title: string; rows: Row[] }) {
  if (!rows.length) return null;
  return (
    <div>
      <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h4>
      <ul className="divide-y divide-slate-100">
        {rows.map((r) => (
          <li key={r.key} className="flex flex-wrap items-baseline justify-between gap-x-4 py-1.5 text-sm">
            <span><span className="font-medium">{r.titre}</span>{r.detail ? <span className="text-slate-600"> · {r.detail}</span> : null}</span>
            <Source r={r} />
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Ce que les actes d'une société apprennent : capital, cessions, mandats, filiales, sociétés citées, points à creuser. */
export default function ActFacts({ societe, invId }: { societe: any; invId: string }) {
  const docs: any[] = (societe.documents || []).filter((d: any) => d.faits);
  if (!docs.length) return null;
  const syn = societe.synthese || {};
  const capital = syn.capital;
  const groups: [string, Row[]][] = [
    ["Nominations et fins de mandat", collect(docs, (f) => f.mandats, (m) => ({
      titre: m.qui.label, detail: [cap(m.action), m.fonction, m.date && dateFr(m.date), term(m.duree)].filter(Boolean).join(", "),
    }))],
    ["Durée des mandats prévue par les statuts", collect(docs, (f) => f.durees_mandats, (m) => ({ titre: cap(m.fonction), detail: term(m.duree) }))],
    ["Apports en nature", collect(docs, (f) => f.apports_nature, (a) => ({ titre: `${num(a.valeur)} €`, detail: (a.biens || []).join(", ") }))],
    ["Commissaire aux apports", collect(docs, (f) => f.commissaire_apports, (c) => ({ titre: CAA[c.constat] || c.constat }))],
    ["Filiales et participations", collect(docs, (f) => f.filiales, (x) => ({ titre: [x.forme, x.nom].filter(Boolean).join(" "), detail: `${num(x.pourcentage)} %` }))],
    ["Autres mandats déclarés des dirigeants", collect(docs, (f) => f.autres_mandats, (m) => ({ titre: m.qui.label, detail: `${m.fonction}, ${m.societe}` }))],
    ["Sociétés citées par leur SIREN", collect(docs, (f) => f.societes_citees, (c) => ({ titre: c.nom || "Nom non lu", detail: [`SIREN ${c.siren}`, c.role].filter(Boolean).join(", ") }))],
    ["Clauses et événements à connaître", collect(docs, (f) => f.mentions, (m) => ({ titre: m.libelle }))],
  ];
  const cessions: any[] = syn.cessions || [];
  const ces = (c: any): Row => ({
    key: `${c.cedant.label}${c.cessionnaire.label}${c.date}${c.nombre}`, sure: c.statut === "lu", pdf: c.pdf, page: c.page, document: c.document, date: c.date_document,
    titre: `${c.cedant.label} cède ${c.nombre} ${c.nature}(s) à ${c.cessionnaire.label}`,
    detail: [c.prix != null && `${num(c.prix)} €`, c.prix_unitaire != null && `${num(c.prix_unitaire)} € l'unité`, c.date && dateFr(c.date)].filter(Boolean).join(", "),
  });
  const sales = cessions.map(ces);
  const doubtful = [...sales, ...groups.flatMap(([, rows]) => rows)].filter((r) => !r.sure);
  const holders: any[] = capital?.associes || [];
  const sureHolders = holders.filter((a) => a.statut === "lu");
  doubtful.push(...holders.filter((a) => a.statut !== "lu").map((a) => ({
    key: `h${a.label}`, titre: a.label, detail: `${a.nombre} ${a.nature}(s)`, sure: false, pdf: `${capital.pdf}#page=${a.page}`, page: a.page, document: capital.document, date: capital.date_document,
  })));
  const empty = !sureHolders.length && !sales.length && !(syn.presents_hors_tableau || []).length && groups.every(([, r]) => !r.length);
  if (empty) return null;
  const name = (p: any) => p.entity_id
    ? <Link href={`/investigations/${invId}/entities/${p.entity_id}`} className="font-medium hover:underline">{p.label}</Link>
    : <span className="font-medium">{p.label}</span>;

  return (
    <>
      {(syn.a_creuser || []).length > 0 && (
        <div className="card border-blue-200 bg-blue-50/60 p-5">
          <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-blue-900"><Search className="h-4 w-4" /> À creuser</h3>
          <ul className="space-y-2 text-sm text-slate-800">
            {syn.a_creuser.map((x: any, i: number) => (
              <li key={i}>{x.texte} <a href={apiFile(x.pdf)} target="_blank" rel="noreferrer" className="whitespace-nowrap text-xs text-blue-700 hover:underline">Ouvrir le PDF</a></li>
            ))}
          </ul>
        </div>
      )}
      <div className="card space-y-5 p-5">
        <div>
          <h3 className="text-sm font-semibold">Ce que les actes apprennent</h3>
          <p className="text-xs text-slate-500">Lu automatiquement dans les documents déposés. Le capital est celui du dernier acte qui le détaille : il a pu changer depuis.</p>
        </div>
        {sureHolders.length > 0 && (
          <div>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
              Capital, acte déposé le {dateFr(capital.date_document)}{capital.moment ? ` (${capital.moment})` : ""}
            </h4>
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500"><th className="py-1 font-normal">Associé</th><th className="py-1 text-right font-normal">Titres</th><th className="py-1 text-right font-normal">Part</th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {sureHolders.map((a, i) => (
                  <tr key={i}><td className="py-1.5">{name(a)}</td><td className="py-1.5 text-right tabular-nums">{num(a.nombre)}</td>
                    <td className="py-1.5 text-right tabular-nums">{a.pourcentage != null ? `${num(a.pourcentage)} %` : ""}</td></tr>
                ))}
              </tbody>
            </table>
            <div className="mt-1 flex flex-wrap items-baseline justify-between gap-2 text-xs text-slate-500">
              <span>{capital.complet ? `Total vérifié : ${num(capital.total)} titres.` : "Tableau incomplet : le total des titres lus ne correspond pas au capital."}</span>
              <Source r={{ pdf: `${capital.pdf}#page=${capital.page}`, page: capital.page, document: capital.document }} />
            </div>
          </div>
        )}
        {(syn.presents_hors_tableau || []).some((p: any) => p.statut === "lu") && (
          <div>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Associés présents en assemblée, part non précisée</h4>
            <ul className="text-sm">
              {syn.presents_hors_tableau.filter((p: any) => p.statut === "lu").map((p: any, i: number) => (
                <li key={i} className="flex flex-wrap items-baseline justify-between gap-x-4 py-1">
                  <span>{name(p)}{p.represente_par ? <span className="text-slate-600"> · représenté(e) par {p.represente_par.label}</span> : null}</span>
                  <Source r={{ pdf: p.pdf, page: p.page, document: p.document, date: p.date_document }} />
                </li>
              ))}
            </ul>
          </div>
        )}
        {(syn.anciens || []).some((p: any) => p.statut === "lu") && (
          <p className="text-sm"><span className="text-slate-500">Anciens associés : </span>
            {syn.anciens.filter((p: any) => p.statut === "lu").map((p: any, i: number) => <span key={i}>{i ? ", " : ""}{name(p)}</span>)}</p>
        )}
        <List title="Cessions de titres" rows={sales.filter((r) => r.sure)} />
        {groups.map(([t, rows]) => <List key={t} title={t} rows={rows.filter((r) => r.sure)} />)}
      </div>
      {doubtful.length > 0 && (
        <div className="card border-amber-300 bg-amber-50/60 p-5">
          <h3 className="mb-1 flex items-center gap-2 text-sm font-semibold text-amber-900"><PenLine className="h-4 w-4" /> Lectures possibles, à vérifier sur le PDF</h3>
          <p className="mb-2 text-xs text-amber-900/80">Noms ou chiffres mal reconnus. Ils ne créent aucun lien dans la cartographie.</p>
          <ul className="divide-y divide-amber-200/60 text-sm">
            {doubtful.map((r) => (
              <li key={r.key} className="flex flex-wrap items-baseline justify-between gap-x-4 py-1.5"><span>{r.titre}{r.detail ? ` · ${r.detail}` : ""} ?</span><Source r={r} /></li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
