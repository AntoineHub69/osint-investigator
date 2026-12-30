"use client";
import { Fragment, Suspense, use, useCallback, useMemo, useState, useEffect } from "react";
import useSWR, { useSWRConfig } from "swr";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FileDown, RotateCw, AlertTriangle, Sparkles, Send, Loader2, Square, GitCompare, Bell, Play } from "lucide-react";
import { api, downloadFile, fetcher, dateFr, REL_LABEL } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";
import LeadsPanel from "@/components/LeadsPanel";
import { useAction } from "@/lib/useAction";
import NonDiffusible from "@/components/NonDiffusible";
import GraphExplorer from "@/components/GraphExplorer";
import GraphView from "@/components/GraphView";
import FinancialPanel from "@/components/FinancialPanel";
import SectorPanel from "@/components/SectorPanel";
import PersonProfile from "@/components/PersonProfile";
import PressPanel from "@/components/PressPanel";
import ContractsPanel from "@/components/ContractsPanel";
import H2aPanel from "@/components/H2aPanel";
import SanctionsPanel from "@/components/SanctionsPanel";
import OffshorePanel from "@/components/OffshorePanel";
import BalancePanel from "@/components/BalancePanel";
import ActsPanel from "@/components/ActsPanel";
import ReadingBanner from "@/components/ReadingBanner";
import ExecutiveSummary from "@/components/ExecutiveSummary";
import BridgesPanel from "@/components/BridgesPanel";
import { ActCrossings } from "@/components/ActCitations";
import ChangesPanel from "@/components/ChangesPanel";
import LegalityPanel, { LegalitySummary } from "@/components/LegalityPanel";
import ScorePanel from "@/components/ScorePanel";
import TruncatedBanner, { nextCap } from "@/components/TruncatedBanner";
import SourcesState, { DegradedBanner } from "@/components/SourcesState";
import { DocumentsTable, KV, RedFlagCard, SourceRefs, Timeline } from "@/components/Blocks";

const BODACC_LIB: Record<string, string> = {
  creation: "Créations", immatriculation: "Immatriculations", modification: "Modifications", dpc: "Dépôts des comptes",
  collective: "Procédures collectives", conciliation: "Conciliations", vente: "Ventes et cessions", radiation: "Radiations",
  divers: "Divers", retablissement_professionnel: "Rétablissement professionnel",
};

const TABS = [
  ["synthese", "Synthèse"], ["legalite", "Légalité"], ["redflags", "Red flags"], ["graphe", "Graphe"], ["carto", "Cartographie"], ["finances", "Finances"],
  ["personnes", "Dirigeants"], ["societes", "Sociétés liées"], ["timeline", "Chronologie"],
  ["marches", "Marchés publics"], ["presse", "Presse et web"], ["sanctions", "Sanctions"], ["offshore", "Offshore Leaks"], ["h2a", "Auditeurs (H2A)"], ["actes", "Actes"], ["historique", "Historique"], ["documents", "Documents"], ["sources", "Sources"], ["journal", "Journal"],
] as const;

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <Suspense fallback={<div className="p-8 text-slate-500">Chargement…</div>}>
      <InvestigationPage id={id} />
    </Suspense>
  );
}

function InvestigationPage({ id }: { id: string }) {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") || "synthese";
  const { data: inv, mutate, error: pollError } = useSWR<any>(`/api/investigations/${id}`, fetcher, {
    // Le suivi continue même après une erreur réseau (API en redémarrage, délai dépassé)
    // Pendant la lecture des actes, qui peut durer des heures, seul le suivi léger ci-dessous est relancé
    refreshInterval: (d) => (!d || ((d.status === "running" || d.status === "pending") && !d.lecture) ? 2500 : 0),
    refreshWhenHidden: true,
    errorRetryInterval: 3000,
    errorRetryCount: 1000,
    dedupingInterval: 1000,
  });
  const { mutate: mutateAll } = useSWRConfig();
  const { run, error: actionError, busy, clear } = useAction();
  const { run: runPdf, error: pdfError, busy: pdfBusy, clear: clearPdf } = useAction();
  const reading = !!inv?.lecture && (inv.status === "running" || inv.status === "pending");
  const { data: follow, error: followError } = useSWR<any>(reading ? `/api/investigations/${id}/suivi` : null, fetcher, {
    refreshInterval: 5000, refreshWhenHidden: true, errorRetryInterval: 5000, errorRetryCount: 100000,
  });
  // Les résultats sont consultables dès les premiers résultats, avant la fin de la lecture des actes
  const done = inv?.status === "done" || reading;
  const key = (p: string) => (done ? `/api/investigations/${id}/${p}` : null);
  const { data: flags, mutate: mutateFlags } = useSWR<any[]>(key("redflags"), fetcher);
  const { data: legality, mutate: mutateLegality } = useSWR<any>(tab === "synthese" || tab === "legalite" ? key("legality") : null, fetcher);
  const { data: graph } = useSWR<any>(tab === "carto" || tab === "personnes" || tab === "societes" ? key("graph") : null, fetcher);
  const { data: explore, error: exploreError } = useSWR<any>(tab === "graphe" ? key("graph/explore") : null, fetcher);
  const { data: fin, mutate: mutateFin } = useSWR<any>(tab === "finances" || tab === "synthese" ? key("financials") : null, fetcher);
  const { data: timeline } = useSWR<any[]>(tab === "timeline" ? key("timeline") : null, fetcher);
  const { data: docs, mutate: mutateDocs } = useSWR<any[]>(tab === "documents" || tab === "sanctions" ? key("documents") : null, fetcher,
    { refreshInterval: (d) => (d?.some((x: any) => x.data?.lecture?.en_cours) ? 4000 : 0) });
  const { data: actes, mutate: mutateActes } = useSWR<any>(tab === "actes" ? key("actes") : null, fetcher);
  const { data: sources } = useSWR<any[]>(tab === "sources" ? key("sources") : null, fetcher);
  const { data: press } = useSWR<any>(tab === "presse" ? key("press") : null, fetcher);
  const { data: contracts } = useSWR<any>(tab === "marches" ? key("public-contracts") : null, fetcher);
  const { data: hyp } = useSWR<any>(tab === "synthese" ? key("hypotheses") : null, fetcher);
  const { data: changes } = useSWR<any>(tab === "historique" ? key("changes") : null, fetcher);
  const followed = follow?.lecture ? `${follow.lecture.lus}/${follow.lecture.total}` : null;
  useEffect(() => { if (followed) mutateActes(); }, [followed, mutateActes]);
  // Fin de la lecture (ou arrêt) : tout est relu, les actes ont pu compléter chaque onglet
  const over = reading && follow && !follow.lecture;
  useEffect(() => {
    if (over) void mutateAll((k) => typeof k === "string" && k.startsWith(`/api/investigations/${id}`));
  }, [over, id, mutateAll]);
  const onSelect = useCallback((eid: string) => router.push(`/investigations/${id}/entities/${eid}`), [id, router]);
  const setTab = (t: string) => router.replace(`/investigations/${id}?tab=${t}`, { scroll: false });

  if (!inv) return <div className="p-8 text-slate-500">Chargement…</div>;
  const root = inv.root;
  const ident = root?.data?.identite || {};
  const isPerson = root?.kind === "person";
  const profile = root?.data?.profil_personne;
  const tabs = isPerson
    ? TABS.filter(([k]) => k !== "finances" && k !== "historique").map(([k, l]) => [k, k === "personnes" ? "Codirigeants" : k === "societes" ? "Sociétés" : k === "synthese" ? "Fiche personne" : l] as const)
    : TABS;

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <header className="flex flex-col gap-4 md:flex-row md:items-start">
        <div className="min-w-0 flex-1">
          <Link href="/investigations" className="text-xs text-slate-500 hover:underline">← Investigations</Link>
          <h1 className="mt-1 truncate text-2xl font-semibold tracking-tight">{root?.label || inv.title}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-500">
            <StatusBadge status={inv.status} progress={inv.progress} lecture={reading ? follow?.lecture || inv.lecture : null} />
            {(pollError || followError) && (inv.status === "running" || inv.status === "pending") && (
              <span className="text-xs text-amber-700">Connexion à l'API interrompue, nouvelle tentative…</span>
            )}
            {inv.root_siren && <span>SIREN {inv.root_siren}</span>}
            {isPerson && (
              <span className="badge bg-blue-50 text-blue-700">
                Personne{root?.data?.date_de_naissance ? ` · né(e) en ${profile?.personne?.naissance || root.data.date_de_naissance}` : " · date de naissance non précisée"}
              </span>
            )}
            <span>· profondeur {inv.depth}</span>
            <span>· lancée le {dateFr(inv.created_at)}</span>
            {ident.non_diffusible && <span className="badge bg-amber-100 text-amber-800">Non diffusible</span>}
            {ident.etat_administratif && (
              <span className={`badge ${ident.etat_administratif === "A" ? "bg-emerald-50 text-emerald-700" : "bg-slate-200 text-slate-700"}`}>
                {ident.etat_administratif === "A" ? "Active" : "Cessée"}
              </span>
            )}
          </div>
        </div>
        <div className="flex gap-2">
          {(inv.status === "running" || inv.status === "pending") && (
            <StopButton onStop={run(async () => { await api(`/api/investigations/${id}/stop`, { method: "POST" }); mutate(); })} />
          )}
          {inv.reprenable && (
            <button className="btn-ghost" disabled={busy} title="Continue à la première étape inachevée, sans refaire les précédentes"
              onClick={run(async () => { await api(`/api/investigations/${id}/resume`, { method: "POST" }); await mutate(); })}>
              <Play className="h-4 w-4" /> Reprendre
            </button>
          )}
          <button className="btn-ghost" disabled={busy || inv.status === "running" || inv.status === "pending"}
            onClick={run(async () => { await api(`/api/investigations/${id}/rerun`, { method: "POST" }); await mutate(); })}>
            <RotateCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} /> {busy ? "Relance…" : "Relancer"}
          </button>
          {inv.root_siren && (
            <button className="btn-ghost" disabled={busy}
              onClick={run(async () => {
                await api("/api/watches", { method: "POST", body: JSON.stringify({ siren: inv.root_siren, label: root?.label || "", investigation_id: id }) });
                router.push("/surveillance");
              })}>
              <Bell className="h-4 w-4" /> Surveiller
            </button>
          )}
          <Link className={`btn-ghost ${inv.status === "done" ? "" : "pointer-events-none opacity-50"}`} href={`/comparer?a=${id}`}>
            <GitCompare className="h-4 w-4" /> Comparer
          </Link>
          <button className="btn-primary" disabled={!done || pdfBusy} onClick={runPdf(() => downloadFile(`/api/investigations/${id}/report.pdf`))}>
            <FileDown className="h-4 w-4" /> {pdfBusy ? "Préparation…" : "Rapport PDF"}
          </button>
        </div>
      </header>
      {(actionError || pdfError) && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          {actionError || pdfError} <button className="ml-2 underline" onClick={() => { clear(); clearPdf(); }}>Fermer</button>
        </div>
      )}

      {reading && <ReadingBanner lecture={follow?.lecture || inv.lecture} paused={(follow?.status || inv.status) === "pending"} log={follow?.log} onOpen={() => setTab("actes")} />}
      {!done && (
        <div className="card p-5">
          {inv.status === "stopped" ? (
            <div className="flex items-center gap-2 text-slate-700"><Square className="h-4 w-4" /> Investigation arrêtée avant la collecte de l'entreprise cible. Vous pouvez la relancer.</div>
          ) : inv.status === "error" ? (
            <div className="flex items-center gap-2 text-red-700"><AlertTriangle className="h-5 w-5" /> {inv.error}</div>
          ) : (
            <>
              <div className="mb-2 flex justify-between text-sm"><span>{inv.status === "pending" ? (inv.position > 1 ? `En file d'attente, position ${inv.position}` : "En file d'attente, démarrage imminent") : "Investigation en cours…"}</span><span className="tabular-nums">{inv.progress} %</span></div>
              <div className="h-2 overflow-hidden rounded-full bg-slate-100"><div className="h-full bg-teal-500 transition-all" style={{ width: `${inv.progress}%` }} /></div>
            </>
          )}
          <LogList log={inv.log} max={8} />
        </div>
      )}

      {done && (
        <>
          {inv.error && <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">{inv.error}. « Reprendre » ne refait que ces étapes.</div>}
          <TruncatedBanner cut={root?.data?.collecte_tronquee} busy={busy || inv.status !== "done"}
            onRerun={run(async () => { await api(`/api/investigations/${id}/rerun?max_entities=${nextCap(root.data.collecte_tronquee)}`, { method: "POST" }); await mutate(); })} />
          <DegradedBanner sources={inv.sources_etat} onOpen={() => setTab("sources")} />
          <section className="grid grid-cols-2 gap-3 md:grid-cols-6">
            {[
              ["Score de risque", inv.risk_score === null ? "n.c." : `${inv.risk_score}/100`],
              ["Red flags", flags?.length ?? "…"],
              ["Graves", (inv.counts.red_flags.critical || 0) + (inv.counts.red_flags.high || 0)],
              ["Sociétés", inv.counts.companies],
              ["Personnes", inv.counts.persons],
              ["Appels sources", inv.counts.sources],
            ].map(([k, v]) => (
              <div key={k as string} className="card p-4">
                <div className="text-xs text-slate-500">{k}</div>
                <div className="mt-1 text-2xl font-semibold tabular-nums">{v as any}</div>
              </div>
            ))}
          </section>

          <nav className="flex gap-1 overflow-x-auto border-b border-slate-200">
            {tabs.map(([k, label]) => (
              <button key={k} onClick={() => setTab(k)}
                className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${tab === k ? "border-slate-900 font-medium text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
                {label}{k === "redflags" && flags ? ` (${flags.length})` : ""}
              </button>
            ))}
          </nav>

          {tab === "synthese" && (
            <div className="grid gap-6 lg:grid-cols-3">
              <div className="lg:col-span-3"><ScorePanel detail={inv.risk_detail} onOpen={() => setTab("redflags")} /></div>
              <div className="lg:col-span-3"><LegalitySummary data={legality} onOpen={() => setTab("legalite")} /></div>
              {root?.data?.ponts_dossiers?.length > 0 && <div className="lg:col-span-3"><BridgesPanel ponts={root.data.ponts_dossiers} /></div>}
              {isPerson && (
                <div className="lg:col-span-3">
                  <PersonProfile profile={profile} invId={id} press={inv.options?.press !== false} />
                </div>
              )}
              <div className="space-y-6 lg:col-span-2">
                {!isPerson && <NonDiffusible data={root?.data} />}
                <section className="card p-5">
                  <div className="mb-2 flex items-center justify-between">
                    <h2 className="font-semibold">Synthèse exécutive</h2>
                    <span className="text-xs text-slate-400">Moteur : {inv.summary_engine}</span>
                  </div>
                  <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{inv.summary}</div>
                  <ExecutiveSummary data={inv.synthese} />
                </section>
                {!isPerson && <section className="card p-5">
                  <h2 className="mb-3 font-semibold">Identité</h2>
                  <KV rows={[
                    ["Dénomination", ident.non_diffusible ? `${root?.label} (non diffusible au répertoire)` : ident.nom_complet], ["SIREN", ident.siren], ["Forme juridique (code)", ident.nature_juridique],
                    ["Activité (NAF)", ident.activite_principale], ["Création", dateFr(ident.date_creation)],
                    ["Catégorie", ident.categorie_entreprise], ["Effectif", ident.tranche_effectif_libelle || ident.tranche_effectif_salarie],
                    ["Établissements ouverts", `${ident.nombre_etablissements_ouverts ?? "?"} / ${ident.nombre_etablissements ?? "?"}`],
                    ["Siège", root?.data?.siege?.adresse], ["TVA", Array.isArray(ident.tva) ? ident.tva.join(", ") : ident.tva],
                  ]} />
                  <div className="mt-2 text-xs text-slate-500">Source : Annuaire des entreprises <SourceRefs ids={root?.source_ids} invId={id} /></div>
                </section>}
                <section className="space-y-3">
                  <h2 className="font-semibold">Principaux signaux</h2>
                  {(flags || []).slice(0, 4).map((f) => <RedFlagCard key={f.id} f={f} invId={id} />)}
                  {flags && !flags.length && <p className="text-sm text-slate-500">Aucun signal d'alerte détecté.</p>}
                </section>
              </div>
              <div className="space-y-6">
                <AskPanel invId={id} />
                {hyp?.pistes ? <LeadsPanel pistes={hyp.pistes} /> : (
                  <section className="card p-5">
                    <h2 className="mb-2 font-semibold">Hypothèses d'investigation</h2>
                    <ol className="list-decimal space-y-2 pl-5 text-sm text-slate-700">{(hyp?.hypotheses || []).map((h: string, i: number) => <li key={i}>{h}</li>)}</ol>
                  </section>
                )}
                {!isPerson && <section className="card p-5">
                  <h2 className="mb-2 font-semibold">BODACC</h2>
                  <ul className="divide-y divide-slate-100 text-sm">
                    {Object.entries(root?.data?.bodacc?.familles || {}).map(([k, v]) => (
                      <li key={k} className="flex justify-between py-1.5"><span className="text-slate-600">{BODACC_LIB[k] || k}</span><span className="tabular-nums">{v as any}</span></li>
                    ))}
                  </ul>
                  <div className="mt-2 text-xs text-slate-500">Dépôts des comptes (clôtures) : {(root?.data?.bodacc?.depots_comptes || []).slice(-6).join(", ") || "aucun"}</div>
                </section>}
              </div>
            </div>
          )}

          {tab === "legalite" && (
            <LegalityPanel data={legality} flags={flags} invId={id} busy={busy || reading}
              onRefresh={run(async () => {
                await mutateLegality(api(`/api/investigations/${id}/legality`, { method: "POST" }), { revalidate: false });
                await Promise.all([mutateFlags(), mutate()]);
              })} />
          )}

          {tab === "redflags" && (
            <div className="space-y-3">
              {(flags || []).map((f) => <RedFlagCard key={f.id} f={f} invId={id} />)}
              {flags && !flags.length && <p className="text-sm text-slate-500">Aucun signal détecté par les règles sur les sources consultées.</p>}
            </div>
          )}

          {tab === "graphe" && (explore ? <GraphExplorer data={explore} invId={id} onOpenEntity={onSelect} />
            : <p className={exploreError ? "text-sm text-red-700" : ""}>{exploreError ? `Graphe indisponible : ${exploreError.message}` : "Chargement du graphe…"}</p>)}
          {tab === "carto" && <div className="space-y-6">{graph ? <GraphView graph={graph} onSelect={onSelect} /> : <p>Chargement du graphe…</p>}<BridgesPanel ponts={root?.data?.ponts_dossiers} /></div>}
          {tab === "finances" && (
            <div className="space-y-6">
              <FinancialPanel analysis={fin?.analysis} />
              <BalancePanel data={fin?.lecture_bilan} invId={id} />
              {fin?.analysis?.series?.length > 0 && <SectorPanel invId={id} benchmark={fin?.benchmark} onDone={() => mutateFin()} />}
            </div>
          )}
          {tab === "personnes" && graph && <EntityList graph={graph} kind="person" invId={id} />}
          {tab === "societes" && graph && <EntityList graph={graph} kind="company" invId={id} />}
          {tab === "timeline" && <div className="card p-6">{timeline ? <Timeline events={timeline} invId={id} /> : "Chargement…"}</div>}
          {tab === "marches" && <ContractsPanel data={contracts} invId={id} />}
          {tab === "presse" && <PressPanel data={press} invId={id} />}
          {tab === "sanctions" && <SanctionsPanel data={root?.data?.sanctions} h2a={root?.data?.h2a} docs={docs} invId={id} />}
          {tab === "offshore" && <OffshorePanel data={root?.data?.offshore} invId={id} />}
          {tab === "h2a" && <H2aPanel data={root?.data?.h2a} invId={id} />}
          {tab === "actes" && <div className="space-y-6"><ActCrossings items={actes?.recoupements} />{actes ? <ActsPanel lecture={actes.lecture} invId={id} reading={reading} /> : <p>Chargement…</p>}</div>}
          {tab === "historique" && <ChangesPanel data={changes} siren={inv.root_siren} />}
          {tab === "documents" && (docs ? <DocumentsTable docs={docs} invId={id} reading={reading} onChange={() => { mutateDocs(); mutate(); }} /> : <p>Chargement…</p>)}
          {tab === "sources" && <div className="space-y-4"><SourcesState sources={inv.sources_etat} /><SourcesTable sources={sources || []} invId={id} /></div>}
          {tab === "journal" && <div className="card p-5"><LogList log={inv.log} /></div>}
        </>
      )}
    </div>
  );
}

function StopButton({ onStop }: { onStop: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  return (
    <button className="btn border border-red-200 bg-white text-red-700 hover:bg-red-50" disabled={busy}
      title="Arrête la collecte et conclut avec les données déjà obtenues"
      onClick={async () => {
        if (!confirm("Arrêter l'investigation ? Les données déjà collectées seront conservées et analysées.")) return;
        setBusy(true);
        try { await onStop(); } catch (e: any) { alert(e.message); } finally { setBusy(false); }
      }}>
      {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-4 w-4 fill-current" />} Arrêter
    </button>
  );
}

function LogList({ log, max }: { log: any[]; max?: number }) {
  const items = max ? (log || []).slice(-max) : log || [];
  return (
    <ul className="mt-3 space-y-1 break-words font-mono text-xs">
      {items.map((l: any, i: number) => (
        <li key={i} className={l.level === "error" ? "text-red-600" : l.level === "warning" ? "text-amber-700" : "text-slate-600"}>
          <span className="text-slate-400">{l.t?.slice(11, 19)}</span> {l.msg}{l.mem ? <span className="ml-1 text-slate-300">· {l.mem} Mo</span> : null}
        </li>
      ))}
    </ul>
  );
}

function EntityList({ graph, kind, invId }: { graph: any; kind: string; invId: string }) {
  const byId = useMemo(() => Object.fromEntries(graph.nodes.map((n: any) => [n.id, n])), [graph]);
  const rows = graph.nodes.filter((n: any) => n.kind === kind && !n.is_root).sort((a: any, b: any) => a.depth - b.depth || b.risk_score - a.risk_score);
  return (
    <div className="card overflow-x-auto">
      <table className="w-full">
        <thead><tr><th className="th">{kind === "person" ? "Personne" : "Société"}</th><th className="th">Niveau</th><th className="th">Liens</th><th className="th text-right">Alertes</th><th className="th text-right">Score</th></tr></thead>
        <tbody>
          {rows.map((n: any) => {
            const links = graph.edges.filter((e: any) => e.source === n.id || e.target === n.id);
            return (
              <tr key={n.id} className="hover:bg-slate-50">
                <td className="td">
                  <Link href={`/investigations/${invId}/entities/${n.id}`} className="font-medium hover:underline">{n.label}</Link>
                  {n.siren && <div className="text-xs text-slate-500">SIREN {n.siren}{n.etat_administratif === "C" ? " · cessée" : ""}</div>}
                </td>
                <td className="td">{n.depth}</td>
                <td className="td text-xs text-slate-600">
                  {links.slice(0, 4).map((e: any) => {
                    const other = byId[e.source === n.id ? e.target : e.source];
                    return <div key={e.id}>{REL_LABEL[e.kind] || e.kind}{e.role ? ` (${e.role})` : ""} → {other?.label}</div>;
                  })}
                  {links.length > 4 && <div className="text-slate-400">+ {links.length - 4} autres</div>}
                </td>
                <td className="td text-right tabular-nums">{n.flags}</td>
                <td className="td text-right tabular-nums">{n.risk_score}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function SourcesTable({ sources, invId }: { sources: any[]; invId: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const [payload, setPayload] = useState<any>(null);
  useEffect(() => {
    const h = typeof window !== "undefined" ? window.location.hash.slice(1) : "";
    if (h) setOpen(h);
  }, []);
  useEffect(() => {
    if (!open) return;
    setPayload(null);
    api(`/api/investigations/${invId}/sources/${open}`).then(setPayload).catch(() => setPayload({ error: true }));
  }, [open, invId]);
  return (
    <div className="card overflow-x-auto">
      <table className="w-full">
        <thead><tr><th className="th">#</th><th className="th">Source</th><th className="th">Requête</th><th className="th">Collecte</th><th className="th">SHA-256</th></tr></thead>
        <tbody>
          {sources.map((s, i) => (
            <Fragment key={s.id}>
              <tr id={s.id} className={`cursor-pointer hover:bg-slate-50 ${open === s.id ? "bg-teal-50" : ""}`} onClick={() => setOpen(open === s.id ? null : s.id)}>
                <td className="td tabular-nums">{i + 1}</td>
                <td className="td">{s.source_name}{s.public_url && <a className="ml-2 text-xs text-teal-700 underline" href={s.public_url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>fiche publique</a>}</td>
                <td className="td max-w-md break-all font-mono text-[11px] text-slate-600">{s.url}</td>
                <td className="td whitespace-nowrap text-xs">{new Date(s.fetched_at).toLocaleString("fr-FR")}</td>
                <td className="td font-mono text-[11px] text-slate-500">{s.sha256?.slice(0, 12)}…</td>
              </tr>
              {open === s.id && (
                <tr key={s.id + "-p"}><td colSpan={5} className="td bg-slate-50">
                  <pre className="max-h-80 overflow-auto text-[11px]">{payload ? JSON.stringify(payload.payload, null, 2) : "Chargement…"}</pre>
                </td></tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AskPanel({ invId }: { invId: string }) {
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [answer, setAnswer] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <section className="card p-5">
      <h2 className="mb-2 flex items-center gap-2 font-semibold"><Sparkles className="h-4 w-4 text-teal-600" /> Interroger l'IA</h2>
      <form className="flex gap-2" onSubmit={async (e) => {
        e.preventDefault(); setLoading(true); setErr(null); setAnswer(null);
        try {
          const r = await api<any>(`/api/investigations/${invId}/ask`, { method: "POST", body: JSON.stringify({ question: q }) });
          if (r.error) setErr(r.error); else setAnswer(r.answer);
        } catch (x: any) { setErr(x.message); } finally { setLoading(false); }
      }}>
        <input className="input" placeholder="Ex. : quels liens entre les dirigeants ?" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn-primary" disabled={loading || q.length < 3}>{loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}</button>
      </form>
      {err && <p className="mt-2 text-xs text-amber-700">{err}</p>}
      {answer && <div className="mt-3 whitespace-pre-wrap text-sm text-slate-700">{answer}</div>}
      <p className="mt-2 text-[11px] text-slate-400">Réponses fondées uniquement sur les données collectées. À vérifier.</p>
    </section>
  );
}
