"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import cytoscape from "cytoscape";
// @ts-ignore - pas de types publiés
import fcose from "cytoscape-fcose";
import { ExternalLink, X } from "lucide-react";
import ProofButton from "@/components/ProofButton";
import { REL_LABEL, SEVERITY, apiFile, dateFr } from "@/lib/api";

cytoscape.use(fcose);

const RED = "#e11d1d";
const ORANGE = "#ea7a0c";
const FAMILIES: Record<string, { label: string; color: string; style?: string }> = {
  mandat: { label: "Mandat", color: "#64748b" },
  detention: { label: "Détention", color: "#0f766e" },
  flux: { label: "Flux financier ou loyer", color: "#2563eb" },
  adresse: { label: "Adresse", color: "#b7791f", style: "dotted" },
  acte: { label: "Acte INPI", color: "#8b5cf6", style: "dashed" },
  homonyme: { label: "Homonyme potentiel", color: "#94a3b8", style: "dashed" },
  alerte: { label: "Alerte légale", color: RED },
};
const KINDS: Record<string, { label: string; color: string; shape: string }> = {
  company: { label: "Société", color: "#0d9488", shape: "round-rectangle" },
  person: { label: "Personne physique", color: "#257de0", shape: "ellipse" },
  act: { label: "Acte INPI", color: "#8b5cf6", shape: "tag" },
  address: { label: "Adresse", color: "#d99a2b", shape: "diamond" },
  market: { label: "Marché public", color: "#475569", shape: "hexagon" },
};
const KIND_LABEL: Record<string, string> = {
  ...REL_LABEL, marche: "Marché public attribué", sous_traitance: "Sous-traitance déclarée", cession: "Prix d'une cession de titres", loyer: "Loyer ou bail cité dans un acte",
  convention: "Convention citée dans un acte", depot: "Acte déposé", cite_dans: "Cité dans l'acte", homonyme: "Homonyme potentiel", alerte: "Alerte légale",
};
const SEVERE = ["medium", "high", "critical"];
const severe = (x: any) => SEVERE.includes(x.gravite);
const flagged = (x: any) => !!x.gravite && x.gravite !== "info";
const euros = (v: number) => v.toLocaleString("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });

type Selection = { type: "node" | "edge"; id: string } | null;

/** Liens et nœuds à montrer : on part du centre et on avance de `depth` liens parmi ceux que les filtres laissent passer. */
export function visible(data: any, f: { center: string | null; depth: number; onlyFlagged: boolean; year: number | null; undated: boolean; families: Record<string, boolean> }) {
  const edges = data.edges.filter((e: any) => {
    if (f.families[e.famille] === false) return false;
    if (f.year === null) return true;
    if (!e.date_connue && !f.undated) return false;
    return !(e.debut && e.debut > f.year) && !(e.fin && e.fin < f.year);
  });
  const near: Record<string, any[]> = {};
  for (const e of edges) { (near[e.source] ||= []).push(e); (near[e.target] ||= []).push(e); }
  const nodes = new Map<string, number>();
  if (f.center) nodes.set(f.center, 0);
  let front = f.center ? [f.center] : [];
  for (let d = 1; d <= f.depth && front.length; d++) {
    const next: string[] = [];
    for (const id of front) for (const e of near[id] || []) {
      const other = e.source === id ? e.target : e.source;
      if (!nodes.has(other)) { nodes.set(other, d); next.push(other); }
    }
    front = next;
  }
  let shown = edges.filter((e: any) => nodes.has(e.source) && nodes.has(e.target));
  let keep = new Set(nodes.keys());
  if (f.onlyFlagged) {
    shown = shown.filter(flagged);
    keep = new Set<string>(data.nodes.filter((n: any) => keep.has(n.id) && (n.id === f.center || flagged(n))).map((n: any) => n.id));
    for (const e of shown) { keep.add(e.source); keep.add(e.target); }
  }
  return { nodes: keep, edges: new Set<string>(shown.map((e: any) => e.id)) };
}

export default function GraphExplorer({ data, invId, onOpenEntity }: { data: any; invId: string; onOpenEntity: (id: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [center, setCenter] = useState<string | null>(data.racine);
  const [depth, setDepth] = useState(2);
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [year, setYear] = useState<number | null>(null);
  const [undated, setUndated] = useState(true);
  const [size, setSize] = useState<"score" | "ca">("score");
  const [families, setFamilies] = useState<Record<string, boolean>>({});
  const [selected, setSelected] = useState<Selection>(null);
  const [query, setQuery] = useState("");

  const nodeById = useMemo(() => Object.fromEntries(data.nodes.map((n: any) => [n.id, n])), [data]);
  const edgeById = useMemo(() => Object.fromEntries(data.edges.map((e: any) => [e.id, e])), [data]);
  const flags = useMemo(() => Object.fromEntries(data.alertes.map((f: any) => [f.id, f])), [data]);
  const present = useMemo(() => new Set(data.edges.map((e: any) => e.famille)), [data]);
  const view = useMemo(() => visible(data, { center, depth, onlyFlagged, year, undated, families }), [data, center, depth, onlyFlagged, year, undated, families]);
  const topCa = useMemo(() => Math.max(1, ...data.nodes.filter((n: any) => n.kind !== "market").map((n: any) => n.ca || 0)), [data]);

  useEffect(() => {
    if (!box.current) return;
    const px = (n: any, by: string) => {
      if (n.kind === "act" || n.kind === "address") return 16;
      // Surface proportionnelle à la valeur : le côté suit la racine carrée
      const share = by === "score" ? (n.score || 0) / 100 : Math.min(1, (n.ca || 0) / topCa);
      return 16 + 44 * Math.sqrt(share);
    };
    const cy = cytoscape({
      container: box.current,
      elements: [
        ...data.nodes.map((n: any) => ({ data: { id: n.id, label: n.label, kind: n.kind, s_score: px(n, "score"), s_ca: px(n, "ca"), root: n.is_root ? 1 : 0,
          other: n.dossier ? 1 : 0, closed: n.fermee ? 1 : 0, alert: severe(n) ? 2 : flagged(n) ? 1 : 0 } })),
        ...data.edges.map((e: any) => ({ data: { id: e.id, source: e.source, target: e.target, family: e.famille, alert: severe(e) ? 2 : flagged(e) ? 1 : 0,
          label: e.pourcentage != null ? `${e.pourcentage} %` : e.montant ? euros(e.montant) : "" } })),
      ],
      style: [
        { selector: "node", style: { label: "data(label)", "font-size": 9, color: "#0f172a", "text-valign": "bottom", "text-margin-y": 4, "text-max-width": "120px", "text-wrap": "ellipsis",
          width: "data(s_score)", height: "data(s_score)", "border-width": 2, "border-color": "#ffffff" } },
        { selector: "node.by-ca", style: { width: "data(s_ca)", height: "data(s_ca)" } },
        ...Object.entries(KINDS).map(([k, v]) => ({ selector: `node[kind="${k}"]`, style: { shape: v.shape, "background-color": v.color } })),
        { selector: "node[other = 1]", style: { "border-style": "double", "border-color": "#1e3a8a", "border-width": 5 } },
        { selector: "node[root = 1]", style: { "background-color": "#0f172a", "font-size": 12, "font-weight": "bold" } },
        { selector: "node[closed = 1]", style: { "background-opacity": 0.45 } },
        { selector: "node[alert = 1]", style: { "border-color": ORANGE, "border-width": 2 } },
        { selector: "node[alert = 2]", style: { "border-color": RED, "border-width": 3 } },
        { selector: "edge", style: { width: 1.5, "curve-style": "bezier", "target-arrow-shape": "triangle", "arrow-scale": 0.7, label: "data(label)", "font-size": 8, color: "#334155",
          "text-background-color": "#fff", "text-background-opacity": 0.85 } },
        ...Object.entries(FAMILIES).map(([k, v]) => ({ selector: `edge[family="${k}"]`, style: { "line-color": v.color, "target-arrow-color": v.color, "line-style": v.style || "solid" } })),
        { selector: 'edge[family="homonyme"], edge[family="adresse"], edge[family="alerte"]', style: { "target-arrow-shape": "none" } },
        { selector: "edge[alert = 1]", style: { "line-color": ORANGE, "target-arrow-color": ORANGE, width: 2 } },
        { selector: "edge[alert = 2]", style: { "line-color": RED, "target-arrow-color": RED, width: 3 } },
        { selector: ".hidden", style: { display: "none" } },
        { selector: ".faded", style: { opacity: 0.15 } },
        { selector: ":selected", style: { "border-color": "#f2a600", "border-width": 5, "line-color": "#f2a600", "target-arrow-color": "#f2a600" } },
      ] as any,
      layout: { name: "null" } as any,
      wheelSensitivity: 0.25,
    });
    cy.on("tap", "node", (ev) => setSelected({ type: "node", id: ev.target.id() }));
    cy.on("tap", "edge", (ev) => setSelected({ type: "edge", id: ev.target.id() }));
    cy.on("tap", (ev) => { if (ev.target === cy) setSelected(null); });
    cyRef.current = cy;
    return () => { cyRef.current = null; cy.destroy(); };
  }, [data, topCa]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.batch(() => {
      cy.nodes().forEach((n) => { n.toggleClass("hidden", !view.nodes.has(n.id())); });
      cy.edges().forEach((e) => { e.toggleClass("hidden", !view.edges.has(e.id())); });
    });
    const shown = cy.elements().not(".hidden");
    shown.layout({ name: "fcose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 95, nodeDimensionsIncludeLabels: true, randomize: true, fit: true, padding: 40 } as any).run();
    if (cy.zoom() > 1.6) { cy.zoom(1.6); cy.center(shown); }
  }, [view, data]);

  // Le panneau latéral réduit la zone de dessin : on recadre pour qu'aucun nœud ne passe dessous
  const open = !!selected;
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.resize();
    const shown = cy.elements().not(".hidden");
    if (shown.length) cy.fit(shown, 40);
    if (cy.zoom() > 1.6) { cy.zoom(1.6); cy.center(shown); }
  }, [open]);

  useEffect(() => { cyRef.current?.nodes().toggleClass("by-ca", size === "ca"); }, [size, data]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.elements().removeClass("faded");
    const q = query.trim().toLowerCase();
    if (q.length < 2) return;
    const hits = cy.nodes().not(".hidden").filter((n) => (n.data("label") || "").toLowerCase().includes(q));
    if (!hits.length) return;
    cy.elements().not(hits.closedNeighborhood()).addClass("faded");
  }, [query, view]);

  const reset = () => { setCenter(data.racine); setDepth(2); setOnlyFlagged(false); setYear(null); setUndated(true); setFamilies({}); setQuery(""); setSelected(null); };
  const [from, to] = data.annees || [null, null];
  const isolated = center !== data.racine;
  const label = (id: string) => nodeById[id]?.label || "?";

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-slate-100 px-4 py-3 text-xs">
        <div className="flex items-center gap-1.5" role="group" aria-label="Profondeur">
          Profondeur
          {[1, 2, 3].map((d) => (
            <button key={d} aria-pressed={depth === d} onClick={() => setDepth(d)}
              className={`rounded border px-2 py-0.5 ${depth === d ? "border-slate-900 bg-slate-900 text-white" : "border-slate-300"}`}>{d}</button>
          ))}
        </div>
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={onlyFlagged} onChange={(e) => setOnlyFlagged(e.target.checked)} /> Masquer les liens sains</label>
        {from && (
          <span className="flex items-center gap-1.5">
            <label className="flex items-center gap-1.5">Année
              <select className="input w-auto py-0.5 text-xs" value={year ?? ""} onChange={(e) => setYear(e.target.value ? Number(e.target.value) : null)}>
                <option value="">Toutes</option>
                {Array.from({ length: to - from + 1 }, (_, i) => to - i).map((y) => <option key={y} value={y}>{y}</option>)}
              </select>
            </label>
            {year !== null && <label className="flex items-center gap-1.5"><input type="checkbox" checked={undated} onChange={(e) => setUndated(e.target.checked)} /> garder les liens sans date publiée</label>}
          </span>
        )}
        <label className="flex items-center gap-1.5">Taille
          <select className="input w-auto py-0.5 text-xs" value={size} onChange={(e) => setSize(e.target.value as any)}>
            <option value="score">Score de risque</option><option value="ca">Chiffre d&apos;affaires</option>
          </select>
        </label>
        <input className="input max-w-48 py-1 text-xs" aria-label="Rechercher un nœud" placeholder="Rechercher un nœud…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <span className="ml-auto text-slate-500">{view.nodes.size} nœuds, {view.edges.size} liens</span>
        <button className="btn-ghost py-1 text-xs" onClick={reset}>Réinitialiser</button>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-slate-100 px-4 py-2 text-xs">
        {Object.entries(FAMILIES).filter(([k]) => present.has(k)).map(([k, v]) => (
          <label key={k} className="flex items-center gap-1.5">
            <input type="checkbox" checked={families[k] !== false} onChange={(e) => setFamilies({ ...families, [k]: e.target.checked })} />
            <span className="inline-block w-5 border-t-2" style={{ borderColor: v.color, borderStyle: v.style || "solid" }} />{v.label}
          </label>
        ))}
      </div>
      {isolated && (
        <div className="flex items-center gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
          Sous-réseau isolé autour de {label(center!)}.
          <button className="underline" onClick={() => setCenter(data.racine)}>Revenir à la cible</button>
        </div>
      )}
      <div className="flex flex-col lg:flex-row">
        <div className="relative min-w-0 flex-1">
          <div ref={box} data-testid="graphe" className="h-[600px] w-full" />
          {view.edges.size === 0 && (
            <p className="pointer-events-none absolute inset-x-0 top-6 text-center text-sm text-slate-500">
              {onlyFlagged ? "Aucun lien signalé avec ces filtres." : "Aucun lien avec ces filtres."}
            </p>
          )}
        </div>
        {selected && (
          <aside className="max-h-[600px] w-full overflow-y-auto border-t border-slate-200 p-4 text-sm lg:w-96 lg:border-l lg:border-t-0" aria-label="Détail">
            {selected.type === "edge" && edgeById[selected.id]
              ? <EdgeDetail e={edgeById[selected.id]} label={label} flags={flags} invId={invId} onClose={() => setSelected(null)} onNode={(id) => setSelected({ type: "node", id })} />
              : nodeById[selected.id] && (
                <NodeDetail n={nodeById[selected.id]} edges={data.edges.filter((e: any) => view.edges.has(e.id) && (e.source === selected.id || e.target === selected.id))}
                  label={label} flags={flags} invId={invId} center={center} onClose={() => setSelected(null)} onEdge={(id) => setSelected({ type: "edge", id })}
                  onIsolate={() => { setCenter(selected.id); setDepth(1); }} onOpen={onOpenEntity} />
              )}
          </aside>
        )}
      </div>
      <div className="space-y-1.5 border-t border-slate-100 px-4 py-3 text-xs text-slate-600">
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm bg-slate-900" /> Cible</span>
          {Object.values(KINDS).map((k) => <span key={k.label} className="flex items-center gap-1.5"><Shape shape={k.shape} color={k.color} /> {k.label}</span>)}
          <span className="flex items-center gap-1.5"><span className="h-3.5 w-3.5 rounded-sm border-4 border-double border-blue-900" /> Cible d&apos;un autre dossier</span>
          <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-4" style={{ borderColor: RED }} /> Alerte moyenne à critique</span>
          <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2" style={{ borderColor: ORANGE }} /> Alerte faible</span>
        </div>
        <p>Cliquer sur un lien affiche sa source. Un lien rouge est à vérifier, il ne prouve pas une infraction. Les loyers et factures entre sociétés ne sont pas publics : seuls ceux cités dans un acte lu apparaissent.</p>
        {data.limites.map((t: string) => <p key={t}>{t}.</p>)}
      </div>
    </div>
  );
}

function Shape({ shape, color }: { shape: string; color: string }) {
  const paths: Record<string, string> = { diamond: "M6 0L12 6L6 12L0 6Z", hexagon: "M3 1H9L12 6L9 11H3L0 6Z", tag: "M0 1H8L12 6L8 11H0Z", "round-rectangle": "M1 1H11V11H1Z", ellipse: "M6 0A6 6 0 1 1 6 12A6 6 0 1 1 6 0Z" };
  return <svg width="12" height="12" aria-hidden><path d={paths[shape]} fill={color} /></svg>;
}

function Head({ kind, title, onClose }: { kind: string; title: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-2">
      <div className="min-w-0"><div className="text-xs text-slate-500">{kind}</div><h3 className="break-words font-semibold">{title}</h3></div>
      <button onClick={onClose} aria-label="Fermer le détail" className="text-slate-500 hover:text-slate-900"><X className="h-4 w-4" /></button>
    </div>
  );
}

function Alerts({ ids, flags, invId }: { ids: string[]; flags: Record<string, any>; invId: string }) {
  if (!ids.length) return null;
  return (
    <div className="mt-3 space-y-2">
      <h4 className="font-medium">Alertes</h4>
      {ids.map((i) => flags[i]).filter(Boolean).map((f) => (
        <div key={f.id} className="rounded border border-slate-200 p-2">
          <span className={`badge ${SEVERITY[f.severity]?.cls || ""}`}>{SEVERITY[f.severity]?.label || f.severity}</span> {f.title}
          <div>{f.a_preuve && <ProofButton flag={{ ...f, evidence: [1] }} invId={invId} />}</div>
        </div>
      ))}
    </div>
  );
}

function EdgeDetail({ e, label, flags, invId, onClose, onNode }: { e: any; label: (id: string) => string; flags: any; invId: string; onClose: () => void; onNode: (id: string) => void }) {
  const period = e.debut || e.fin ? [e.debut && `depuis ${e.debut}`, e.fin && `jusqu'en ${e.fin}`].filter(Boolean).join(", ") : null;
  return (
    <>
      <Head kind={FAMILIES[e.famille]?.label || "Lien"} title={e.famille === "alerte" ? "Rapprochement signalé" : KIND_LABEL[e.kind] || e.kind} onClose={onClose} />
      <p className="mt-2">
        <button className="text-teal-700 underline" onClick={() => onNode(e.source)}>{label(e.source)}</button> →{" "}
        <button className="text-teal-700 underline" onClick={() => onNode(e.target)}>{label(e.target)}</button>
      </p>
      {e.role && <p className="mt-1">{e.role}</p>}
      {e.pourcentage != null && <p className="mt-1">Part du capital : {e.pourcentage.toLocaleString("fr-FR")} %</p>}
      {e.date_connue ? period && <p className="mt-1 text-slate-600">Période relevée : {period}</p>
        : e.famille !== "alerte" && <p className="mt-1 text-xs text-slate-500">Date du lien non publiée{period ? `, sociétés existantes ${period}` : ""}.</p>}
      {e.incertain && <p className="mt-2 rounded bg-amber-50 p-2 text-xs text-amber-900">Rapprochement par le nom seul, à vérifier.</p>}
      {e.lignes?.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">{e.lignes.map((l: string, i: number) => <li key={i}>{l}</li>)}</ul>}
      <Alerts ids={e.alertes} flags={flags} invId={invId} />
      <h4 className="mt-3 font-medium">Source</h4>
      {!e.sources.length && <p className="text-xs text-slate-500">{e.alertes.length ? "Voir la preuve de l'alerte ci-dessus." : "Aucune source enregistrée pour ce lien."}</p>}
      <ul className="mt-1 space-y-2 text-xs">
        {e.sources.map((s: any, i: number) => (
          <li key={i}>
            {s.extrait && <blockquote className="mb-1 border-l-4 border-amber-400 bg-amber-50 px-2 py-1">{s.extrait}</blockquote>}
            {s.pdf ? <a className="font-medium text-teal-700 underline" href={apiFile(s.pdf)} target="_blank" rel="noreferrer">{s.nom}{s.page ? `, page ${s.page}` : ""}</a>
              : s.url ? <a className="inline-flex items-center gap-1 font-medium text-teal-700 underline" href={s.url} target="_blank" rel="noreferrer">{s.nom} <ExternalLink className="h-3 w-3" /></a>
                : <span className="font-medium">{s.nom}</span>}
            {s.consulte_le && <span className="text-slate-500"> consulté le {dateFr(s.consulte_le)}</span>}
            {s.sha256 && <span className="block break-all font-mono text-[10px] text-slate-500">SHA-256 : {s.sha256}</span>}
          </li>
        ))}
      </ul>
      {e.dossier && <Link className="mt-3 inline-block text-teal-700 underline" href={`/investigations/${e.dossier}?tab=graphe`}>Ouvrir le dossier d&apos;origine</Link>}
    </>
  );
}

function NodeDetail({ n, edges, label, flags, invId, center, onClose, onEdge, onIsolate, onOpen }: {
  n: any; edges: any[]; label: (id: string) => string; flags: any; invId: string; center: string | null; onClose: () => void; onEdge: (id: string) => void; onIsolate: () => void; onOpen: (id: string) => void;
}) {
  const sorted = [...edges].sort((a, b) => Number(severe(b)) - Number(severe(a)) || Number(flagged(b)) - Number(flagged(a)));
  const inDossier = (n.kind === "company" || n.kind === "person") && !n.id.startsWith("index:");
  return (
    <>
      <Head kind={KINDS[n.kind]?.label || n.kind} title={n.label} onClose={onClose} />
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
        {n.siren && <><dt className="text-slate-500">SIREN</dt><dd>{n.siren}</dd></>}
        {(inDossier || n.dossier) && <><dt className="text-slate-500">Score de risque</dt><dd>{n.score}/100</dd></>}
        {n.ca != null && <><dt className="text-slate-500">{n.kind === "market" ? "Montant des marchés" : "Chiffre d'affaires"}</dt><dd>{euros(n.ca)}{n.ca_exercice ? ` (clos le ${dateFr(n.ca_exercice)})` : ""}</dd></>}
        {n.fermee && <><dt className="text-slate-500">État</dt><dd>Cessée</dd></>}
      </dl>
      <div className="mt-3 flex flex-wrap gap-2">
        {n.id !== center && <button className="btn-ghost py-1 text-xs" onClick={onIsolate}>Isoler ce sous-réseau</button>}
        {inDossier && <button className="btn-ghost py-1 text-xs" onClick={() => onOpen(n.id)}>Ouvrir la fiche</button>}
        {n.pdf && <a className="btn-ghost py-1 text-xs" href={apiFile(n.pdf)} target="_blank" rel="noreferrer">Ouvrir l&apos;acte</a>}
        {n.dossier && <Link className="btn-ghost py-1 text-xs" href={`/investigations/${n.dossier}?tab=graphe`}>Ouvrir son dossier</Link>}
      </div>
      <Alerts ids={n.alertes} flags={flags} invId={invId} />
      <h4 className="mt-3 font-medium">Liens affichés ({edges.length})</h4>
      <ul className="mt-1 space-y-1 text-xs">
        {sorted.slice(0, 40).map((e) => (
          <li key={e.id}>
            <button className="text-left hover:underline" onClick={() => onEdge(e.id)}>
              <span className="font-medium" style={{ color: severe(e) ? RED : flagged(e) ? "#b45309" : undefined }}>{KIND_LABEL[e.kind] || e.kind}</span> : {label(e.source === n.id ? e.target : e.source)}
            </button>
          </li>
        ))}
        {edges.length > 40 && <li className="text-slate-500">Et {edges.length - 40} autres liens.</li>}
      </ul>
    </>
  );
}
