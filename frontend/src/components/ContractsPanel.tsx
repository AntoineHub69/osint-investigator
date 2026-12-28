"use client";
import { useState } from "react";
import Link from "next/link";
import { ExternalLink, Info } from "lucide-react";
import { dateFr } from "@/lib/api";
import { RedFlagCard, SourceRefs } from "@/components/Blocks";

const eur = (v: number | null | undefined) =>
  v == null ? "—" : new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(v);

/** Marchés publics (DECP) de la société enquêtée et des sociétés de ses dirigeants, acheteurs publics identifiés et
 *  alertes de conflit d'intérêts (élu de l'acheteur, acheteur sur le territoire d'un élu, représentation d'intérêts). */
export default function ContractsPanel({ data, invId }: { data: any; invId: string }) {
  if (!data) return <p className="text-sm text-slate-500">Chargement…</p>;
  if (!data.disponible)
    return (
      <div className="card p-5 text-sm text-slate-500">
        Marchés publics non lus pour cette investigation (antérieure à cette fonction) : relancez l'investigation pour les obtenir.
      </div>
    );
  const withContracts = (data.societes || []).filter((s: any) => s.total);
  const total = withContracts.reduce((a: number, s: any) => a + (s.montant_total || 0), 0);
  return (
    <div className="space-y-6">
      <section className="card border-slate-200 bg-slate-50/60 p-5">
        <div className="flex gap-3 text-sm text-slate-700">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-slate-500" />
          <div className="space-y-1">
            <p>
              <b>{data.societes_interrogees ?? data.societes?.length} société(s)</b> interrogée(s) dans les données essentielles de la commande
              publique (DECP), comme titulaire ou co-titulaire : <b>{withContracts.length}</b> attributaire(s), {eur(total)} au total.
              {data.acheteurs_identifies ? <> {data.acheteurs_identifies} acheteur(s) public(s) identifié(s) et croisé(s) avec leurs élus.</> : null}
            </p>
            <p className="text-xs text-slate-500">
              Couverture : marchés publiés par les acheteurs (obligatoire au-delà de 40 000 € HT), depuis 2019 environ. Le montant est celui
              de la notification ; pour un accord-cadre, c'est souvent le maximum prévu et non la somme payée.
              {data.societes_en_echec ? ` ${data.societes_en_echec} société(s) n'ont pas pu être vérifiées (source indisponible).` : ""}
              {data.ancien_format ? " Investigation antérieure : seule la société enquêtée a été vérifiée, relancez-la pour le reste." : ""}
            </p>
          </div>
        </div>
      </section>

      {(data.alertes || []).length > 0 && (
        <section className="space-y-3">
          <h3 className="text-base font-semibold">Alertes : élus, territoires et représentants d'intérêts</h3>
          {data.alertes.map((f: any) => <RedFlagCard key={f.id} f={f} invId={invId} />)}
        </section>
      )}

      <section className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr><th className="th">Société</th><th className="th">Lien</th><th className="th text-right">Marchés</th>
              <th className="th text-right">Montant</th><th className="th">Période</th><th className="th"></th></tr>
          </thead>
          <tbody>
            {(data.societes || []).map((s: any) => (
              <tr key={s.entity_id} className="border-t border-slate-100">
                <td className="td font-medium">
                  <Link href={`/investigations/${invId}/entities/${s.entity_id}`} className="hover:underline">{s.label}</Link>
                  <div className="text-xs text-slate-500">SIREN {s.siren}</div>
                </td>
                <td className="td text-sm text-slate-600">{s.lien}</td>
                <td className="td text-right tabular-nums">{s.total ?? "—"}{s.co_titulaire ? <div className="text-xs text-slate-500">dont {s.co_titulaire} en groupement</div> : null}</td>
                <td className="td text-right tabular-nums">{s.total ? eur(s.montant_total) : "—"}</td>
                <td className="td text-sm text-slate-600">{s.periode?.debut ? `${dateFr(s.periode.debut)} – ${dateFr(s.periode.fin)}` : "—"}</td>
                <td className="td text-right">
                  <a href={`https://data.economie.gouv.fr/explore/dataset/decp-2022-marches-valides/table/?q=${s.siren}`} target="_blank" rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs text-teal-700 hover:underline">DECP <ExternalLink className="h-3 w-3" /></a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <Subcontracts societes={data.societes || []} />

      {withContracts.map((s: any) => <Company key={s.entity_id} s={s} invId={invId} />)}
    </div>
  );
}

/** Actes de sous-traitance déclarés par les acheteurs depuis 2024. */
function Subcontracts({ societes }: { societes: any[] }) {
  const rows = societes.flatMap((s) => (s.sous_traitances || []).map((t: any) => ({ ...t, label: s.label })));
  if (!rows.length) return null;
  return (
    <section className="space-y-3">
      <h3 className="text-base font-semibold">Sous-traitance déclarée <span className="text-sm font-normal text-slate-500">· {rows.length} acte(s) depuis 2024, 50 au plus par société</span></h3>
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr><th className="th">Date</th><th className="th">Société</th><th className="th">Rôle</th><th className="th">Autre partie</th>
              <th className="th">Acheteur</th><th className="th">Objet du marché</th><th className="th text-right">Montant</th></tr>
          </thead>
          <tbody>
            {rows.map((t, i) => (
              <tr key={i} className="border-t border-slate-100 align-top">
                <td className="td whitespace-nowrap text-sm">{dateFr(t.date)}</td>
                <td className="td text-sm">{t.label}</td>
                <td className="td text-sm">{t.role}</td>
                <td className="td whitespace-nowrap text-sm">{t.autre_siren ? `SIREN ${t.autre_siren}` : "—"}</td>
                <td className="td text-sm">{t.acheteur_nom || (t.acheteur_siren ? `SIREN ${t.acheteur_siren}` : "—")}</td>
                <td className="td text-sm text-slate-700">{t.objet}</td>
                <td className="td whitespace-nowrap text-right text-sm tabular-nums">{eur(t.montant)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Company({ s, invId }: { s: any; invId: string }) {
  const [all, setAll] = useState(false);
  const rows = all ? s.marches : s.marches.slice(0, 10);
  return (
    <section className="space-y-3">
      <h3 className="text-base font-semibold">
        {s.label} <span className="text-sm font-normal text-slate-500">· {s.total} marché(s), {eur(s.montant_total)}</span>{" "}
        <SourceRefs ids={s.source_id ? [s.source_id] : []} invId={invId} />
      </h3>
      {s.principaux_acheteurs?.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {s.principaux_acheteurs.slice(0, 8).map((b: any) => (
            <span key={b.siren} className="badge bg-slate-100 text-slate-700" title={`SIREN ${b.siren}`}>
              {b.nom || `SIREN ${b.siren}`}{b.commune ? ` (${b.commune})` : ""} · {b.n} · {eur(b.total)}
            </span>
          ))}
        </div>
      )}
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr><th className="th">Date</th><th className="th">Acheteur</th><th className="th">Objet</th><th className="th text-right">Montant</th><th className="th">Procédure</th></tr>
          </thead>
          <tbody>
            {rows.map((m: any, i: number) => (
              <tr key={`${m.id}-${m.acheteur_siren}-${i}`} className="border-t border-slate-100 align-top">
                <td className="td whitespace-nowrap text-sm">{dateFr(m.datenotification)}</td>
                <td className="td text-sm">{m.acheteur_nom || `SIRET ${m.acheteur_id}`}</td>
                <td className="td text-sm text-slate-700">
                  {m.objet}
                  {m.role === "co-titulaire" && <span className="ml-1 badge bg-blue-50 text-blue-700">co-titulaire</span>}
                </td>
                <td className="td whitespace-nowrap text-right text-sm tabular-nums">{eur(m.montant)}</td>
                <td className="td text-xs text-slate-600">
                  {m.procedure}{m.nature && m.nature !== "Marché" ? ` · ${m.nature}` : ""}
                  {m.offres_recues === 1 && <div className="text-amber-700">1 seule offre reçue</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {(s.marches.length > 10 || s.tronque) && (
          <div className="border-t border-slate-100 px-4 py-2 text-xs text-slate-500">
            {s.marches.length > 10 && (
              <button className="text-teal-700 hover:underline" onClick={() => setAll(!all)}>
                {all ? "Réduire" : `Afficher les ${s.marches.length} marchés chargés`}
              </button>
            )}
            {s.tronque && <span className="ml-2">Les plus récents seulement : les totaux et les principaux acheteurs portent sur l'ensemble des {s.total} marchés.</span>}
          </div>
        )}
      </div>
    </section>
  );
}
