"use client";
import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, ExternalLink, Loader2, Play, ShieldAlert } from "lucide-react";
import { api, dateFr } from "@/lib/api";
import { SourceRefs } from "@/components/Blocks";

const FILTERS = [
  ["tous", "Tous"], ["en_cours", "En cours"], ["passes", "Passés"], ["fermees", "Sociétés fermées"],
  ["courte", "Courte durée"], ["procedure", "Procédure collective"], ["sans_activite", "Sans activité apparente"], ["a_confirmer", "À confirmer"],
] as const;

const eur = (v: number) => `${Math.round(v).toLocaleString("fr-FR")} €`;

function years(days: number | null) {
  if (days === null || days === undefined) return null;
  const m = Math.round(days / 30.4);
  return m < 24 ? `${m} mois` : `${(days / 365).toFixed(1).replace(".", ",")} ans`;
}

/** Fiche d'une personne : identité, risque d'homonymie, mandats qualifiés, interdictions de gérer publiées. */
export default function PersonProfile({ profile, invId, press }: { profile: any; invId: string; press: boolean }) {
  const router = useRouter();
  const [filter, setFilter] = useState<string>("tous");
  const [launching, setLaunching] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!profile) return <section className="card p-5 text-sm text-slate-500">Fiche personne indisponible (relancez l'investigation).</section>;
  const st = profile.stats || {};
  const h = profile.homonymie || {};
  const mandats: any[] = profile.mandats || [];
  const shown = mandats.filter((m) =>
    filter === "tous" ? true : filter === "en_cours" ? m.statut_mandat === "en cours" : filter === "passes" ? m.statut_mandat !== "en cours"
      : filter === "fermees" ? m.etat_administratif === "C" : filter === "courte" ? m.courte_duree
      : filter === "procedure" ? m.procedure_collective : filter === "sans_activite" ? m.sans_activite_apparente : m.a_confirmer);

  async function investigate(siren: string) {
    setLaunching(siren); setError(null);
    try {
      const inv = await api<{ id: string }>("/api/investigations", {
        method: "POST", body: JSON.stringify({ query: siren, depth: 2, options: { press } }),
      });
      router.push(`/investigations/${inv.id}`);
    } catch (x: any) {
      setError(x.message); setLaunching(null);
    }
  }

  const tone = h.niveau === "eleve" ? "border-red-200 bg-red-50 text-red-900" : h.niveau === "moyen" ? "border-amber-200 bg-amber-50 text-amber-900"
    : "border-slate-200 bg-slate-50 text-slate-700";

  return (
    <div className="space-y-6">
      <div className={`flex gap-2 rounded-lg border px-4 py-3 text-sm ${tone}`}>
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        <div>
          <b>{h.niveau === "eleve" ? "Risque d'homonymie élevé" : h.niveau === "moyen" ? "Homonymes écartés" : "Identité rapprochée"}.</b> {h.texte}
          {(h.autres_identites || []).length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-xs">
              {h.autres_identites.map((o: any, i: number) => (
                <li key={i}>{o.label}{o.naissance ? `, né(e) en ${o.naissance}` : ""} : {o.nb_societes} société(s){o.communes?.length ? ` (${o.communes.join(", ")})` : ""}</li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-6">
        {[
          ["Mandats", st.mandats, `${st.en_cours ?? 0} en cours, ${st.passes ?? 0} passé(s)`],
          ["Confirmés au registre", st.confirmes, st.a_confirmer ? `${st.a_confirmer} à confirmer` : "nom, prénom, naissance"],
          ["Sociétés fermées", st.societes_fermees, ""],
          ["Courte durée", st.courte_duree, "fermées en moins de 3 ans"],
          ["Procédures collectives", st.procedures_collectives, ""],
          ["Sans activité apparente", st.sans_activite, "CA < 10 000 €, aucun salarié"],
        ].map(([k, v, sub]) => (
          <div key={k as string} className="card p-4">
            <div className="text-xs text-slate-500">{k}</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">{(v as any) ?? 0}</div>
            {sub && <div className="text-[11px] text-slate-400">{sub}</div>}
          </div>
        ))}
      </section>

      <section className="card">
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-5 py-3">
          <h2 className="mr-auto font-semibold">Mandats passés et présents</h2>
          {FILTERS.map(([k, label]) => (
            <button key={k} onClick={() => setFilter(k)}
              className={`rounded-full px-2.5 py-1 text-xs ${filter === k ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}>
              {label}
            </button>
          ))}
        </div>
        {error && <p className="px-5 pt-3 text-sm text-red-600">{error}</p>}
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr>
              <th className="th">Société</th><th className="th">Fonction</th><th className="th">Mandat</th>
              <th className="th">Vie de la société</th><th className="th">Activité</th><th className="th">Alertes</th><th className="th">Source</th><th className="th"></th>
            </tr></thead>
            <tbody>
              {shown.map((m) => (
                <tr key={m.entity_id} className="align-top hover:bg-slate-50">
                  <td className="td">
                    <Link href={`/investigations/${invId}/entities/${m.entity_id}`} className="font-medium hover:underline">{m.denomination}</Link>
                    <div className="text-xs text-slate-500">SIREN {m.siren}</div>
                  </td>
                  <td className="td text-sm">{(m.fonctions || []).join(", ") || "—"}</td>
                  <td className="td text-sm">
                    <span className={`badge ${m.statut_mandat === "en cours" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}`}>{m.statut_mandat}</span>
                    {m.periode && (
                      <div className="mt-1 text-[11px] text-slate-500">Publié au BODACC du {dateFr(m.periode.premiere_mention)} au {dateFr(m.periode.derniere_mention)}</div>
                    )}
                  </td>
                  <td className="td text-xs text-slate-600">
                    <span className={m.etat_administratif === "C" ? "font-medium text-slate-800" : ""}>
                      {m.etat_administratif === "A" ? "Active" : m.etat_administratif === "C" ? "Fermée" : "État inconnu"}
                    </span>
                    <div>Créée le {dateFr(m.date_creation)}{m.date_fermeture ? `, fermée le ${dateFr(m.date_fermeture)}` : ""}</div>
                    {m.duree_vie_jours !== null && m.duree_vie_jours !== undefined && <div className="text-slate-400">Durée de vie : {years(m.duree_vie_jours)}</div>}
                  </td>
                  <td className="td text-xs text-slate-600">
                    <div>{m.chiffre_affaires == null ? <span className="text-slate-400">CA non publié</span>
                      : <>CA {eur(m.chiffre_affaires)}{m.annee_comptes ? ` (${m.annee_comptes})` : ""}</>}</div>
                    {m.resultat_net != null && <div className="text-slate-400">Résultat {eur(m.resultat_net)}</div>}
                    <div className="text-slate-400">{m.effectif || "Effectif non renseigné"}{m.activite_principale ? ` · NAF ${m.activite_principale}` : ""}</div>
                  </td>
                  <td className="td text-xs">
                    <div className="flex flex-col gap-1">
                      {m.sans_activite_apparente && <span className="badge bg-slate-700 text-white" title="Société active, CA publié inférieur à 10 000 €, aucun salarié déclaré">Sans activité apparente</span>}
                      {m.procedure_collective && (
                        <span className="badge bg-red-600 text-white" title={(m.procedures || []).map((p: any) => `${p.date} : ${p.nature}`).join("\n")}>
                          Procédure collective
                        </span>
                      )}
                      {(m.procedures || []).slice(-2).map((p: any, i: number) => (
                        <a key={i} href={p.url} target="_blank" rel="noreferrer" className="text-red-700 hover:underline">
                          {dateFr(p.date)} : {(p.nature || "").slice(0, 60)}
                        </a>
                      ))}
                      {m.courte_duree && <span className="badge bg-amber-500 text-white">Courte durée</span>}
                      {!m.procedure_collective && !m.courte_duree && !m.sans_activite_apparente && <span className="text-slate-400">—</span>}
                    </div>
                  </td>
                  <td className="td text-xs text-slate-600">
                    {(m.sources || []).join(" + ")}
                    {m.a_confirmer && <div className="text-amber-700" title="Sans date de naissance : homonymie possible">à confirmer</div>}
                    <SourceRefs ids={m.source_ids} invId={invId} />
                  </td>
                  <td className="td text-right">
                    <button className="btn-ghost whitespace-nowrap text-xs" disabled={!!launching || !m.siren}
                      title="Lancer une investigation complète (cascade) sur cette société" onClick={() => investigate(m.siren)}>
                      {launching === m.siren ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />} Investiguer
                    </button>
                  </td>
                </tr>
              ))}
              {!shown.length && <tr><td colSpan={8} className="td text-sm text-slate-500">Aucun mandat dans cette catégorie.</td></tr>}
            </tbody>
          </table>
        </div>
        <p className="px-5 py-3 text-[11px] text-slate-400">
          RNE : dirigeants inscrits au Registre national des entreprises (INPI), avec mois et année de naissance. BODACC : compositions publiées
          depuis 2008, sans date de naissance ; elles révèlent des mandats passés que le registre ne montre plus.
        </p>
      </section>

      <Participations items={profile.participations || []} invId={invId} />

      {(profile.mandats_electifs?.length > 0 || profile.hatvp_personnes?.length > 0) && (
        <section className="card p-5">
          <h2 className="mb-2 font-semibold">Fonctions publiques et influence</h2>
          {profile.mandats_electifs?.length > 0 && (
            <ul className="space-y-1 text-sm">
              {profile.mandats_electifs.map((m: any, j: number) => (
                <li key={j}><b>{m.mandat}</b>{m.fonction && m.mandat !== "Maire" ? ` (${m.fonction})` : ""}{m.territoire ? ` – ${m.territoire}` : ""}
                  <span className="text-xs text-slate-500"> · depuis le {dateFr(m.debut_mandat)} · né(e) le {dateFr(m.date_naissance)}</span></li>
              ))}
              <li className="text-[11px] text-slate-400">Répertoire national des élus (ministère de l'Intérieur), rapproché sur le nom, le prénom et le mois de naissance.</li>
            </ul>
          )}
          {profile.hatvp_personnes?.length > 0 && (
            <ul className="mt-2 space-y-1 text-sm">
              {profile.hatvp_personnes.map((h: any, j: number) => (
                <li key={j}>{h.role === "dirigeant" ? "Dirigeant" : "Collaborateur"} de <b>{h.organisation}</b>, représentant d'intérêts{h.fonction ? ` (${h.fonction})` : ""}</li>
              ))}
              <li className="text-[11px] text-amber-700">Répertoire de la HATVP : rapprochement sur le nom et le prénom seulement (pas de date de naissance publiée), homonymie possible.</li>
            </ul>
          )}
        </section>
      )}
      <section className="card p-5">
        <h2 className="mb-2 flex items-center gap-2 font-semibold"><ShieldAlert className="h-4 w-4 text-red-600" /> Interdictions de gérer et faillites personnelles</h2>
        {(profile.sanctions_bodacc || []).length ? (
          <ul className="space-y-3">
            {profile.sanctions_bodacc.map((s: any, i: number) => (
              <li key={i} className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm">
                <div className="font-medium text-red-900">{s.nature} · {dateFr(s.date)} · {s.tribunal}</div>
                <div className="text-xs text-red-800">Publié au nom de « {s.personne} »</div>
                {s.complement && <p className="mt-1 text-xs text-slate-700">{s.complement}</p>}
                <div className="mt-1 text-xs">
                  {s.societe_citee_liee?.length
                    ? <span className="font-medium text-red-800">Cite {s.societe_citee_liee.join(", ")} : identité très probable.</span>
                    : <span className="text-amber-800">Le BODACC ne publie pas la date de naissance : homonymie possible, lire le jugement.</span>}
                  {s.url && <a className="ml-2 inline-flex items-center gap-1 text-teal-700 underline" href={s.url} target="_blank" rel="noreferrer">Annonce <ExternalLink className="h-3 w-3" /></a>}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-600">Aucun jugement d'interdiction de gérer ni de faillite personnelle publié au BODACC à ce nom.</p>
        )}
        <p className="mt-2 text-[11px] text-slate-400">Le fichier national des interdits de gérer n'est pas public : en cas de doute, interroger le greffe.</p>
      </section>
    </div>
  );
}

const PART_STATUT: Record<string, string> = {
  lu: "Comptes lus",
  confidentiels: "Comptes déposés en confidentialité : non consultables",
  aucun_compte: "Aucun compte déposé à l'INPI",
  scanne: "Comptes numérisés (image) : rien de lisible avec certitude par OCR ; passages éventuels dans l'onglet Actes",
  illisible: "Document illisible",
  indisponible: "INPI indisponible au moment de la collecte",
};

/** Filiales et participations relevées dans les comptes déposés des sociétés de la personne. */
function Participations({ items, invId }: { items: any[]; invId: string }) {
  if (!items.length) return null;
  if (items[0]?.statut === "inpi_non_configure") {
    return (
      <section className="card p-5 text-sm text-slate-600">
        <h2 className="mb-1 font-semibold text-slate-900">Filiales et participations</h2>
        Les comptes déposés n'ont pas pu être lus : l'accès gratuit à l'INPI n'est pas encore configuré sur le serveur.
      </section>
    );
  }
  return (
    <section className="card p-5">
      <h2 className="mb-1 font-semibold">Filiales et participations citées dans les comptes déposés</h2>
      <p className="mb-3 text-xs text-slate-500">
        Lecture automatique du dernier compte annuel public de chaque société (INPI). Un prêt ou un apport en compte courant n'y figure
        que si l'annexe le détaille ; l'absence de résultat ne prouve pas l'absence de lien.
      </p>
      <ul className="space-y-3 text-sm">
        {items.map((it: any) => (
          <li key={it.siren} className="rounded-lg border border-slate-100 p-3">
            <div className="flex flex-wrap items-baseline gap-2">
              <Link href={`/investigations/${invId}/entities/${it.entity_id}`} className="font-medium hover:underline">{it.societe}</Link>
              <span className="text-xs text-slate-500">
                {PART_STATUT[it.statut] || it.statut}{it.exercice ? ` · exercice clos le ${dateFr(it.exercice)}` : ""}
              </span>
              {it.source_id && <SourceRefs ids={[it.source_id]} invId={invId} />}
            </div>
            {it.statut === "lu" && (
              (it.participations || []).length ? (
                <ul className="mt-1 list-disc pl-5 text-xs text-slate-700">
                  {it.participations.map((p: any, i: number) => (
                    <li key={i}>{p.societe}{p.siren ? ` (SIREN ${p.siren})` : ""} <span className="text-slate-400">· {p.via}</span></li>
                  ))}
                </ul>
              ) : <div className="mt-1 text-xs text-slate-500">Aucune filiale ni participation identifiable dans ce document.</div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
