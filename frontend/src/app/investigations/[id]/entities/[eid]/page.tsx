"use client";
import { use } from "react";
import useSWR from "swr";
import Link from "next/link";
import { Building2, User, ExternalLink } from "lucide-react";
import { fetcher, dateFr, REL_LABEL } from "@/lib/api";
import FinancialPanel from "@/components/FinancialPanel";
import NonDiffusible from "@/components/NonDiffusible";
import { DocumentsTable, KV, RedFlagCard, SourceRefs, Timeline } from "@/components/Blocks";

export default function EntityPage({ params }: { params: Promise<{ id: string; eid: string }> }) {
  const { id, eid } = use(params);
  const { data } = useSWR<any>(`/api/investigations/${id}/entities/${eid}`, fetcher);
  if (!data) return <div className="p-8 text-slate-500">Chargement…</div>;
  const e = data.entity;
  const d = e.data || {};
  const ident = d.identite || {};
  const isCompany = e.kind === "company";
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <Link href={`/investigations/${id}?tab=carto`} className="text-xs text-slate-500 hover:underline">← Retour à l'investigation</Link>
        <h1 className="mt-1 flex items-center gap-2 text-2xl font-semibold">
          {isCompany ? <Building2 className="h-6 w-6 text-teal-600" /> : <User className="h-6 w-6 text-blue-600" />}
          {e.label}
        </h1>
        <div className="mt-1 flex flex-wrap gap-2 text-sm text-slate-500">
          {e.siren && <span>SIREN {e.siren}</span>}
          <span>· niveau {e.depth}</span>
          <span>· score de risque {e.risk_score}/100</span>
          {e.siren && (
            <a className="inline-flex items-center gap-1 text-teal-700 hover:underline" target="_blank" rel="noreferrer"
              href={`https://annuaire-entreprises.data.gouv.fr/entreprise/${e.siren}`}>
              Annuaire des entreprises <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </div>
      </div>

      {isCompany && <NonDiffusible data={d} />}
      <section className="card p-5">
        <h2 className="mb-3 font-semibold">{isCompany ? "Identité" : "Fiche personne"}</h2>
        {isCompany ? (
          d.introuvable ? <p className="text-sm text-slate-500">Société non retrouvée dans l'Annuaire des entreprises.</p> :
          d.collecte_incomplete ? <p className="text-sm text-amber-700">Source indisponible lors de la collecte (délai dépassé ou erreur) : relancer l'investigation pour compléter.</p> :
          <KV rows={[
            ["Dénomination", ident.non_diffusible ? e.label : ident.nom_complet], ["Forme juridique (code)", ident.nature_juridique],
            ["Activité (NAF)", ident.activite_principale], ["Création", dateFr(ident.date_creation)],
            ["État", ident.etat_administratif === "A" ? "Active" : ident.etat_administratif === "C" ? `Cessée ${ident.date_fermeture ? "le " + dateFr(ident.date_fermeture) : ""}` : ident.etat_administratif],
            ["Effectif", ident.tranche_effectif_libelle || ident.tranche_effectif_salarie], ["Catégorie", ident.categorie_entreprise],
            ["Siège", d.siege?.adresse],
            ["Établissements", ident.nombre_etablissements !== undefined ? `${ident.nombre_etablissements_ouverts} ouverts / ${ident.nombre_etablissements}` : undefined],
          ]} />
        ) : (
          <>
            <KV rows={[
              ["Nom", d.nom], ["Prénoms", d.prenoms], ["Naissance (mois/année)", d.date_de_naissance || d.annee_de_naissance || "non publiée"],
              ["Nationalité", d.nationalite], ["Origine", d.origine || "RNE via Annuaire des entreprises"],
              ["Mandats identifiés", data.relations.filter((r: any) => r.direction === "out").length],
            ]} />
            <p className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber-800">
              Contrôle d'homonymie : les mandats sont rapprochés sur le nom, le premier prénom et le mois de naissance publiés au RNE.
              {!d.date_de_naissance && " Date de naissance inconnue : identité non confirmée, aucun rapprochement automatique n'a été fait."}
            </p>
          </>
        )}
        <div className="mt-2 text-xs text-slate-500">Sources <SourceRefs ids={e.source_ids} invId={id} /></div>
      </section>

      <section className="card overflow-x-auto">
        <h2 className="px-5 pt-4 font-semibold">Relations ({data.relations.length})</h2>
        <table className="mt-2 w-full">
          <thead><tr><th className="th">Entité liée</th><th className="th">Nature</th><th className="th">Qualité</th><th className="th">Sources</th></tr></thead>
          <tbody>
            {data.relations.map((r: any) => (
              <tr key={r.id}>
                <td className="td"><Link className="font-medium hover:underline" href={`/investigations/${id}/entities/${r.other.id}`}>{r.other.label}</Link>
                  {r.other.siren && <span className="ml-2 text-xs text-slate-500">{r.other.siren}</span>}</td>
                <td className="td text-sm">{REL_LABEL[r.kind] || r.kind}{r.direction === "in" && r.kind === "dirigeant" ? " (de cette société)" : ""}</td>
                <td className="td text-sm">{r.role}{r.data?.premiere_mention && <div className="text-xs text-slate-500">mentionné du {r.data.premiere_mention} au {r.data.derniere_mention}</div>}</td>
                <td className="td"><SourceRefs ids={r.source_ids} invId={id} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {data.red_flags.length > 0 && (
        <section className="space-y-3">
          <h2 className="font-semibold">Signaux d'alerte</h2>
          {data.red_flags.map((f: any) => <RedFlagCard key={f.id} f={f} invId={id} />)}
        </section>
      )}

      {isCompany && (
        <section className="space-y-3">
          <h2 className="font-semibold">Finances</h2>
          <FinancialPanel analysis={data.financials} />
        </section>
      )}

      {d.gouvernance?.length > 0 && (
        <section className="card overflow-x-auto">
          <h2 className="px-5 pt-4 font-semibold">Historique de la gouvernance (BODACC)</h2>
          <table className="mt-2 w-full">
            <thead><tr><th className="th">Date</th><th className="th">Composition publiée</th></tr></thead>
            <tbody>
              {[...d.gouvernance].reverse().map((g: any, i: number) => (
                <tr key={i}><td className="td whitespace-nowrap">{dateFr(g.date)}</td>
                  <td className="td text-sm">{g.roles.map((r: any) => `${r.role} : ${r.nom}`).join(" ; ")}
                    {g.url && <a href={g.url} target="_blank" rel="noreferrer" className="ml-1 text-teal-700"><ExternalLink className="inline h-3 w-3" /></a>}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {(d.audit_documents?.length > 0 || d.comptes_inpi?.bilans_saisis?.length > 0) && (
        <section className="card overflow-x-auto">
          <h2 className="px-5 pt-4 font-semibold">Audit des comptes déposés (INPI)</h2>
          <p className="px-5 text-xs text-slate-500">
            Analyse automatique du texte des PDF, sans OCR : un document numérisé ne peut pas être lu, et une absence de mention n'est jamais une preuve.
          </p>
          <table className="mt-2 w-full">
            <thead><tr><th className="th">Exercice</th><th className="th">Document</th><th className="th">Rapport du CAC</th><th className="th">Éléments relevés</th></tr></thead>
            <tbody>
              {(d.audit_documents || []).map((a: any, i: number) => {
                const m = a.marqueurs || {};
                const found = [
                  m.refus && "refus de certifier", m.reserve && "réserve", m.continuite && "continuité d'exploitation",
                  m.dons && "dons / mécénat", m.conventions && "conventions réglementées", m.comptes_courants && "comptes courants d'associés",
                ].filter(Boolean);
                return (
                  <tr key={i}>
                    <td className="td whitespace-nowrap">{dateFr(a.date_cloture)}</td>
                    <td className="td text-sm">{a.pages_total} p. · {a.texte_exploitable ? "texte lisible" : "numérisé (non lisible)"}
                      {a.signature_numerique ? " · signature électronique" : ""}</td>
                    <td className="td text-sm">{!a.texte_exploitable ? "?" : m.rapport_cac ? (m.signature || a.signature_numerique ? "présent, signé" : "présent, signature non détectée") : "non trouvé"}</td>
                    <td className="td text-sm">{found.length ? found.join(", ") : "—"}</td>
                  </tr>
                );
              })}
              {(d.comptes_inpi?.bilans_saisis || []).filter((b: any) => b.confidentialite).map((b: any, i: number) => (
                <tr key={`c${i}`}><td className="td">{dateFr(b.date_cloture)}</td><td className="td text-sm" colSpan={3}>{b.confidentialite}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {d.etablissements?.length > 0 && (
        <section className="card overflow-x-auto">
          <h2 className="px-5 pt-4 font-semibold">Établissements (INSEE Sirene)</h2>
          <table className="mt-2 w-full">
            <thead><tr><th className="th">SIRET</th><th className="th">Adresse</th><th className="th">Création</th><th className="th">État</th></tr></thead>
            <tbody>{d.etablissements.map((x: any) => (
              <tr key={x.siret}><td className="td font-mono text-xs">{x.siret}{x.est_siege ? " (siège)" : ""}</td><td className="td text-sm">{x.adresse}</td>
                <td className="td">{dateFr(x.date_creation)}</td><td className="td">{x.etat === "A" ? "Actif" : `Fermé (${dateFr(x.date_debut_etat)})`}</td></tr>
            ))}</tbody>
          </table>
        </section>
      )}

      {data.events.length > 0 && <section className="card p-5"><h2 className="mb-3 font-semibold">Chronologie</h2><Timeline events={data.events} invId={id} showEntity={false} /></section>}
      {data.documents.length > 0 && <section className="space-y-2"><h2 className="font-semibold">Documents</h2><DocumentsTable docs={data.documents} invId={id} /></section>}
    </div>
  );
}
