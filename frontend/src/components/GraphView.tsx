"use client";
import { useEffect, useRef, useState } from "react";
import cytoscape from "cytoscape";
// @ts-ignore - pas de types publiés
import fcose from "cytoscape-fcose";
import { REL_LABEL } from "@/lib/api";

cytoscape.use(fcose);

const EDGE_COLORS: Record<string, string> = {
  dirigeant: "#64748b",
  dirigeant_pm: "#6a4ce2",
  participation: "#0e7490",
  ancien_dirigeant: "#a8b3c2",
  adresse_partagee: "#f47230",
  domiciliation: "#b45309",
  commissaire_aux_comptes: "#f2a600",
  actionnaire: "#00b894",
  ancien_actionnaire: "#7fcfb8",
  mandat_declare: "#64748b",
  cite_acte: "#cbd5e1",
  beneficiaire_effectif: "#00b894",
};

const FCOSE = { name: "fcose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 90, randomize: true } as any;

type Mode = "reseau" | "controle";

export default function GraphView({ graph, onSelect }: { graph: any; onSelect: (id: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [filters, setFilters] = useState<Record<string, boolean>>({
    dirigeant: true, dirigeant_pm: true, participation: true, ancien_dirigeant: true, adresse_partagee: true,
    domiciliation: true, commissaire_aux_comptes: true, actionnaire: true, ancien_actionnaire: true, mandat_declare: true, cite_acte: true,
  });
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<Mode>("reseau");
  const chains = graph.chains || { amont: [], aval: [], niveaux_amont: 0, niveaux_aval: 0, personnes_en_tete: [] };
  const doms: any[] = graph.domiciliations || [];
  const hasControl = (chains.amont?.length || 0) + (chains.aval?.length || 0) > 0;

  useEffect(() => {
    if (!ref.current) return;
    const cy = cytoscape({
      container: ref.current,
      elements: [
        ...graph.nodes.map((n: any) => ({ data: { id: n.id, label: n.kind === "address" ? `${n.label} (${n.nombre})` : n.label, kind: n.kind, subtype: n.subtype, risk: n.risk_score, flags: n.flags, closed: n.etat_administratif === "C" ? 1 : 0, niveau: n.niveau_controle } })),
        ...graph.edges.map((e: any) => ({ data: { id: e.id, source: e.source, target: e.target, kind: e.kind, label: e.role || REL_LABEL[e.kind] } })),
      ],
      style: [
        { selector: "node", style: { label: "data(label)", "font-size": 9, color: "#0f172a", "text-valign": "bottom", "text-margin-y": 4, "text-max-width": "110px", "text-wrap": "ellipsis", width: 18, height: 18, "border-width": 2, "border-color": "#ffffff" } },
        { selector: 'node[kind="company"]', style: { shape: "round-rectangle", "background-color": "#00b894" } },
        { selector: 'node[subtype="holding"]', style: { "background-color": "#6a4ce2" } },
        { selector: 'node[kind="person"]', style: { shape: "ellipse", "background-color": "#257de0" } },
        { selector: 'node[kind="address"]', style: { shape: "diamond", "background-color": "#f59e0b", width: 16, height: 16, "font-size": 8, color: "#92400e", "text-max-width": "140px" } },
        { selector: 'node[subtype="domiciliation"]', style: { "background-color": "#b45309" } },
        { selector: 'node[subtype="root"]', style: { "background-color": "#0f172a", width: 34, height: 34, "font-size": 11, "font-weight": "bold" } },
        { selector: "node[closed = 1]", style: { "background-opacity": 0.45, "border-style": "dashed", "border-color": "#64748b" } },
        { selector: "node[risk >= 30]", style: { "border-color": "#dc2626", "border-width": 3 } },
        { selector: "edge", style: { width: 1.2, "curve-style": "bezier", "line-color": "#94a3b8", "target-arrow-shape": "triangle", "target-arrow-color": "#94a3b8", "arrow-scale": 0.7 } },
        ...Object.entries(EDGE_COLORS).map(([k, c]) => ({ selector: `edge[kind="${k}"]`, style: { "line-color": c, "target-arrow-color": c } })),
        { selector: 'edge[kind="dirigeant_pm"], edge[kind="participation"], edge[kind="actionnaire"]', style: { width: 2 } },
        { selector: 'edge[kind="ancien_dirigeant"], edge[kind="adresse_partagee"], edge[kind="ancien_actionnaire"], edge[kind="cite_acte"]', style: { "line-style": "dashed" } },
        { selector: 'edge[kind="domiciliation"]', style: { "line-style": "dotted", "target-arrow-shape": "none" } },
        { selector: ".faded", style: { opacity: 0.12 } },
        { selector: ".hidden", style: { display: "none" } },
        { selector: ".path", style: { "border-color": "#f2a600", "border-width": 4, "line-color": "#f2a600", "target-arrow-color": "#f2a600", width: 3 } },
        { selector: ":selected", style: { "border-color": "#f2a600", "border-width": 4 } },
        { selector: "edge.show-label", style: { label: "data(label)", "font-size": 8, color: "#475569", "text-rotation": "autorotate", "text-background-color": "#fff", "text-background-opacity": 1 } },
      ] as any,
      layout: { name: "null" } as any, // disposition appliquée par l'effet du mode d'affichage
      wheelSensitivity: 0.25,
    });
    cy.on("tap", "node", (evt) => { if (evt.target.data("kind") !== "address") onSelect(evt.target.id()); });
    cy.on("mouseover", "node", (evt) => {
      const n = evt.target;
      cy.elements().addClass("faded");
      n.closedNeighborhood().removeClass("faded");
      n.connectedEdges().addClass("show-label");
    });
    cy.on("mouseout", "node", () => {
      cy.elements().removeClass("faded");
      cy.edges().removeClass("show-label");
    });
    cyRef.current = cy;
    setMode("reseau");
    return () => cy.destroy();
  }, [graph, onSelect]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.edges().forEach((e) => { e.style("display", filters[e.data("kind")] === false ? "none" : "element"); });
  }, [filters]);

  // Vue « chaînes de contrôle » : sociétés rangées par niveau (holdings en haut, filiales en bas),
  // dirigeants des holdings de tête au-dessus ; le reste du réseau est masqué.
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.elements().removeClass("hidden path");
    if (mode === "reseau") {
      cy.layout(FCOSE).run();
      return;
    }
    const rows: Record<number, string[]> = {};
    cy.nodes().forEach((n) => {
      const lvl = n.data("niveau");
      if (lvl !== undefined && lvl !== null) (rows[lvl] ||= []).push(n.id());
    });
    const top = Math.max(0, ...Object.keys(rows).map(Number));
    const headIds = new Set<string>((graph.chains?.personnes_en_tete || []).map((p: any) => p.id));
    headIds.forEach((id) => { if (cy.getElementById(id).nonempty()) (rows[top + 1] ||= []).push(id); });
    const keep = new Set(Object.values(rows).flat());
    const positions: Record<string, { x: number; y: number }> = {};
    Object.entries(rows).forEach(([lvl, ids]) => {
      ids.sort();
      ids.forEach((id, i) => { positions[id] = { x: (i - (ids.length - 1) / 2) * 170, y: -Number(lvl) * 120 }; });
    });
    cy.nodes().forEach((n) => { if (!keep.has(n.id())) n.addClass("hidden"); });
    cy.edges().forEach((e) => {
      const k = e.data("kind");
      const ctrl = k === "dirigeant_pm" || k === "participation" || k === "actionnaire" || (k === "dirigeant" && headIds.has(e.source().id()));
      if (!ctrl || !keep.has(e.source().id()) || !keep.has(e.target().id())) e.addClass("hidden");
    });
    cy.layout({ name: "preset", positions: (n: any) => positions[n.id()] || { x: 0, y: 0 }, fit: true, padding: 40 } as any).run();
  }, [mode, graph]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.elements().removeClass("faded");
    if (query.trim().length < 2) return;
    const q = query.toLowerCase();
    const hits = cy.nodes().filter((n) => (n.data("label") || "").toLowerCase().includes(q));
    if (hits.length) {
      cy.elements().addClass("faded");
      hits.closedNeighborhood().removeClass("faded");
      cy.animate({ fit: { eles: hits, padding: 80 } } as any, { duration: 300 });
    }
  }, [query]);

  const highlight = (ids: string[]) => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.elements().removeClass("path faded");
    const nodes = cy.collection(ids.map((id) => cy.getElementById(id)).filter((n) => n.nonempty()) as any);
    if (!nodes.length) return;
    const edges = nodes.edgesWith(nodes);
    cy.elements().addClass("faded");
    nodes.union(edges).removeClass("faded").addClass("path");
    cy.animate({ fit: { eles: nodes, padding: 80 } } as any, { duration: 300 });
  };

  return (
    <div className="space-y-4">
      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-4 py-2 text-xs">
          <div className="flex overflow-hidden rounded-md border border-slate-200">
            <button className={`px-2.5 py-1 ${mode === "reseau" ? "bg-slate-900 text-white" : "bg-white"}`} onClick={() => setMode("reseau")}>Réseau complet</button>
            <button className={`px-2.5 py-1 ${mode === "controle" ? "bg-slate-900 text-white" : "bg-white"} disabled:opacity-40`} disabled={!hasControl}
              title={hasControl ? "Holdings au-dessus, filiales au-dessous" : "Aucune chaîne de holdings ou de participations relevée"}
              onClick={() => setMode("controle")}>Chaînes de contrôle</button>
          </div>
          <input className="input max-w-56 py-1 text-xs" placeholder="Rechercher un nœud…" value={query} onChange={(e) => setQuery(e.target.value)} />
          {Object.keys(filters).map((k) => (
            <label key={k} className="flex items-center gap-1.5">
              <input type="checkbox" checked={filters[k]} onChange={(e) => setFilters({ ...filters, [k]: e.target.checked })} />
              <span className="inline-block h-0.5 w-4" style={{ background: EDGE_COLORS[k] }} />
              {REL_LABEL[k]}
            </label>
          ))}
          <button className="btn-ghost ml-auto py-1 text-xs" onClick={() => { cyRef.current?.elements().removeClass("path faded"); cyRef.current?.fit(undefined, 30); }}>Recentrer</button>
        </div>
        <div ref={ref} className="h-[560px] w-full bg-[radial-gradient(#e2e8f0_1px,transparent_1px)] [background-size:16px_16px]" />
        <div className="flex flex-wrap gap-4 border-t border-slate-100 px-4 py-2 text-xs text-slate-600">
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm bg-slate-900" /> Cible</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm" style={{ background: "#00b894" }} /> Société</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm" style={{ background: "#6a4ce2" }} /> Holding (dirige ou détient une société)</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-full" style={{ background: "#257de0" }} /> Personne</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rotate-45" style={{ background: "#f59e0b" }} /> Adresse de siège commune</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rotate-45" style={{ background: "#b45309" }} /> Centre de domiciliation</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm border-2 border-red-600" /> Score de risque ≥ 30</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm border border-dashed border-slate-500 opacity-60" /> Cessée</span>
          <span className="ml-auto text-slate-400">Cliquer sur un nœud pour ouvrir sa fiche · survol = relations</span>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="card p-5">
          <h2 className="font-semibold">Chaînes de contrôle</h2>
          <p className="mt-1 text-xs text-slate-500">
            Holdings remontées par les dirigeants personnes morales (une société qui en préside une autre), filiales par les participations citées dans les comptes déposés, associés par les actes lus (part et date indiquées sur le lien).
            Hors actes lus, la répartition du capital n'est pas publiée : une présidence ne prouve pas une détention majoritaire.
          </p>
          {!hasControl && <p className="mt-3 text-sm text-slate-500">Aucune holding ni participation relevée dans les sources consultées.</p>}
          {chains.amont?.length > 0 && (
            <>
              <h3 className="mt-3 text-sm font-medium">Au-dessus de la cible : {chains.niveaux_amont} niveau(x)</h3>
              <ChainList items={chains.amont} dir="amont" onPick={highlight} />
            </>
          )}
          {chains.aval?.length > 0 && (
            <>
              <h3 className="mt-3 text-sm font-medium">Au-dessous : {chains.niveaux_aval} niveau(x)</h3>
              <ChainList items={chains.aval} dir="aval" onPick={highlight} />
            </>
          )}
          {chains.personnes_en_tete?.length > 0 && (
            <div className="mt-3 text-sm">
              <span className="font-medium">Personnes à la tête des holdings : </span>
              {chains.personnes_en_tete.map((p: any, i: number) => (
                <span key={p.id}>{i > 0 && " · "}<button className="hover:underline" onClick={() => onSelect(p.id)}>{p.label}</button>
                  <span className="text-slate-500"> ({p.holdings.join(", ")})</span></span>
              ))}
            </div>
          )}
        </section>

        <section className="card p-5">
          <h2 className="font-semibold">Adresses de siège partagées dans le réseau</h2>
          <p className="mt-1 text-xs text-slate-500">
            Sociétés du réseau (cible, holdings, filiales, sociétés des dirigeants) déclarant le même siège. Les simples voisines d'adresse de la cible sont présentées dans la synthèse.
          </p>
          {!doms.length && <p className="mt-3 text-sm text-slate-500">Aucune adresse de siège commune à plusieurs sociétés du réseau.</p>}
          <ul className="mt-2 space-y-3">
            {doms.map((g) => (
              <li key={g.id} className="rounded-lg border border-slate-100 p-3 text-sm">
                <button className="text-left font-medium hover:underline" onClick={() => highlight([g.id, ...g.societes.map((s: any) => s.id)])}>{g.adresse}</button>
                <div className="mt-0.5 flex flex-wrap gap-2 text-xs">
                  <span className="text-slate-600">{g.nombre} société(s) du réseau</span>
                  {g.cible && <span className="rounded bg-slate-900 px-1.5 text-white">siège de la cible</span>}
                  {g.centre_de_domiciliation && <span className="rounded bg-amber-100 px-1.5 text-amber-800">centre de domiciliation{g.domiciliataire?.length ? ` : ${g.domiciliataire.join(", ")}` : ""}</span>}
                </div>
                <div className="mt-1 text-xs text-slate-600">{g.societes.map((s: any) => s.label).join(" · ")}</div>
                {g.dirigeants_communs?.length > 0 && (
                  <div className="mt-1 text-xs text-slate-600">Dirigeant(s) commun(s) : {g.dirigeants_communs.map((d: any) => `${d.label} (${d.societes.length} sociétés)`).join(", ")}</div>
                )}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}

function ChainList({ items, dir, onPick }: { items: any[]; dir: "amont" | "aval"; onPick: (ids: string[]) => void }) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, 6);
  return (
    <ul className="mt-1 space-y-1.5 text-sm">
      {shown.map((c, i) => {
        const ids = [c.depart.id, ...c.etapes.map((s: any) => s.id), ...(dir === "amont" ? c.personnes_tete.map((p: any) => p.id) : [])];
        return (
          <li key={i}>
            <button className="text-left hover:underline" onClick={() => onPick(ids)}>
              <span className="font-medium">{c.depart.label}</span>
              {c.etapes.map((s: any) => (
                <span key={s.id}> {dir === "amont" ? "←" : "→"} {s.label}{s.role ? <span className="text-slate-500"> ({s.role})</span> : null}</span>
              ))}
              {dir === "amont" && c.personnes_tete.length > 0 && (
                <span className="text-slate-500"> ← {c.personnes_tete.map((p: any) => p.label).join(", ")}</span>
              )}
            </button>
            {c.boucle && <span className="ml-1 rounded bg-red-50 px-1 text-xs text-red-700">boucle de contrôle</span>}
          </li>
        );
      })}
      {items.length > 6 && !all && <li><button className="text-xs text-slate-500 hover:underline" onClick={() => setAll(true)}>Voir les {items.length} chaînes</button></li>}
    </ul>
  );
}
