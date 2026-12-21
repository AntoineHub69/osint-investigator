"use client";
import Link from "next/link";
import { History } from "lucide-react";
import { dateFr, SEVERITY } from "@/lib/api";

export const CHANGE_KIND: Record<string, string> = {
  dirigeants: "Dirigeants", capital: "Capital", siege: "Siège", procedure: "Procédure collective", depot_comptes: "Comptes déposés",
  radiation: "Radiation", etat: "État administratif", denomination: "Dénomination", forme_juridique: "Forme juridique", activite: "Activité",
};

const ORIGIN: Record<string, string> = { enquete: "investigation", surveillance: "surveillance" };

const dt = (v?: string | null) => (v ? new Date(v).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) : "—");

/** Ligne du journal des changements. */
export function ChangeRow({ c, showCompany = false }: { c: any; showCompany?: boolean }) {
  return (
    <div className="p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`badge ${SEVERITY[c.severity]?.cls || ""}`}>{SEVERITY[c.severity]?.label || c.severity}</span>
        <span className="badge bg-slate-100 text-slate-700">{CHANGE_KIND[c.kind] || c.kind}</span>
        {showCompany && (
          <Link className="font-medium hover:underline" href={`/changements?siren=${c.siren}`}>{c.label} <span className="text-xs font-normal text-slate-500">({c.siren})</span></Link>
        )}
        <span>{c.url ? <a className="hover:underline" href={c.url} target="_blank" rel="noreferrer">{c.title}</a> : c.title}</span>
        <span className="ml-auto text-xs text-slate-500">
          relevé le {dt(c.detected_at)} par {c.investigation_id && c.origin === "enquete"
            ? <Link className="underline" href={`/investigations/${c.investigation_id}?tab=historique`}>une investigation</Link>
            : ORIGIN[c.origin] || c.origin}
          {c.previous_at && <> · comparé au passage du {dateFr(c.previous_at)}</>}
        </span>
      </div>
      {c.detail && <div className="mt-1 text-xs text-slate-600">{c.detail}</div>}
      {c.kind === "dirigeants" && Array.isArray(c.before) && Array.isArray(c.after) && (
        <div className="mt-2 grid gap-2 text-xs md:grid-cols-2">
          <div><div className="font-medium text-slate-500">Avant</div>{c.before.join(" · ") || "—"}</div>
          <div><div className="font-medium text-slate-500">Après</div>{c.after.join(" · ") || "—"}</div>
        </div>
      )}
    </div>
  );
}

/** Onglet « Historique » d'une investigation. */
export default function ChangesPanel({ data, siren }: { data: any; siren?: string | null }) {
  if (!data) return <p className="text-slate-500">Chargement…</p>;
  const known = data.etat_connu;
  return (
    <div className="space-y-6">
      <div className="card p-5 text-sm">
        <div className="flex items-center gap-2 text-base font-semibold"><History className="h-5 w-5" /> Historique de la société</div>
        <p className="mt-1 text-slate-600">
          L'état de la société (dirigeants, capital, siège, procédures collectives, comptes déposés, dénomination, forme, activité, état)
          est conservé à chaque investigation et à chaque vérification de surveillance. Chaque passage est comparé au dernier état connu ;
          les différences forment le journal ci-dessous. Le premier passage sert de référence.
        </p>
        <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-slate-700">
          <span>{data.passages} passage(s)</span>
          {data.premier_passage && <span>premier passage le {dateFr(data.premier_passage)}</span>}
          <span>{data.changes?.length || 0} changement(s) relevé(s)</span>
          {data.watched ? <Link className="underline" href="/surveillance">sous surveillance</Link> : <span className="text-slate-500">non surveillée</span>}
          {siren && <Link className="underline" href={`/changements?siren=${siren}`}>voir dans le journal</Link>}
        </div>
        {known && (
          <dl className="mt-4 grid gap-x-6 gap-y-1 text-xs md:grid-cols-2">
            <div><dt className="inline text-slate-500">Capital connu : </dt><dd className="inline">{known.capital ? `${known.capital.montant.toLocaleString("fr-FR")} € (BODACC du ${dateFr(known.capital.date)})` : "non publié"}</dd></div>
            <div><dt className="inline text-slate-500">Siège : </dt><dd className="inline">{known.siege ? [known.siege.adresse, known.siege.commune].filter(Boolean).join(", ") : "—"}</dd></div>
            <div><dt className="inline text-slate-500">Derniers comptes déposés : </dt><dd className="inline">{known.depots_comptes?.length ? `exercice clos le ${dateFr(known.depots_comptes[known.depots_comptes.length - 1])}` : "aucun au BODACC"}</dd></div>
            <div><dt className="inline text-slate-500">Procédures collectives : </dt><dd className="inline">{known.procedures?.length ?? "?"}</dd></div>
            <div className="md:col-span-2"><dt className="inline text-slate-500">Dirigeants : </dt><dd className="inline">{known.dirigeants?.join(" · ") || "—"}</dd></div>
          </dl>
        )}
      </div>

      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Journal des changements</h2>
        <div className="card divide-y divide-slate-100">
          {(data.changes || []).map((c: any) => <ChangeRow key={c.id} c={c} />)}
          {!data.changes?.length && (
            <p className="p-4 text-sm text-slate-500">
              {data.passages > 1 ? "Aucun changement entre les passages." : "Premier passage : l'état actuel sert de référence. Relancez l'investigation ou placez la société sous surveillance pour suivre ses changements."}
            </p>
          )}
        </div>
      </section>

      {!!data.societes_liees?.length && (
        <section className="space-y-2">
          <h2 className="text-lg font-semibold">Changements relevés sur les sociétés liées</h2>
          <div className="card divide-y divide-slate-100">
            {data.societes_liees.map((c: any) => <ChangeRow key={c.id} c={c} showCompany />)}
          </div>
        </section>
      )}

      {!!data.snapshots?.length && (
        <section className="space-y-2">
          <h2 className="text-lg font-semibold">Passages</h2>
          <div className="card overflow-x-auto">
            <table className="w-full">
              <thead><tr><th className="th">Date</th><th className="th">Origine</th><th className="th">Dénomination</th></tr></thead>
              <tbody>
                {data.snapshots.map((s: any) => (
                  <tr key={s.id}>
                    <td className="td text-sm">{dt(s.taken_at)}</td>
                    <td className="td text-sm">{s.origin === "enquete" && s.investigation_id
                      ? <Link className="underline" href={`/investigations/${s.investigation_id}?tab=historique`}>Investigation</Link> : "Surveillance"}</td>
                    <td className="td text-sm">{s.label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
