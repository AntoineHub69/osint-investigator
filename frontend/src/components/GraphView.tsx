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
  ancien_dirigeant: "#a8b3c2",
  adresse_partagee: "#f47230",
  commissaire_aux_comptes: "#f2a600",
  actionnaire: "#00b894",
  beneficiaire_effectif: "#00b894",
};

export default function GraphView({ graph, onSelect }: { graph: { nodes: any[]; edges: any[] }; onSelect: (id: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [filters, setFilters] = useState<Record<string, boolean>>({
    dirigeant: true, dirigeant_pm: true, ancien_dirigeant: true, adresse_partagee: true, commissaire_aux_comptes: true,
  });
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!ref.current) return;
    const cy = cytoscape({
      container: ref.current,
      elements: [
        ...graph.nodes.map((n) => ({ data: { id: n.id, label: n.label, kind: n.kind, subtype: n.subtype, risk: n.risk_score, flags: n.flags, closed: n.etat_administratif === "C" ? 1 : 0 } })),
        ...graph.edges.map((e) => ({ data: { id: e.id, source: e.source, target: e.target, kind: e.kind, label: e.role || REL_LABEL[e.kind] } })),
      ],
      style: [
        { selector: "node", style: { label: "data(label)", "font-size": 9, color: "#0f172a", "text-valign": "bottom", "text-margin-y": 4, "text-max-width": "110px", "text-wrap": "ellipsis", width: 18, height: 18, "border-width": 2, "border-color": "#ffffff" } },
        { selector: 'node[kind="company"]', style: { shape: "round-rectangle", "background-color": "#00b894" } },
        { selector: 'node[subtype="holding"]', style: { "background-color": "#6a4ce2" } },
        { selector: 'node[kind="person"]', style: { shape: "ellipse", "background-color": "#257de0" } },
        { selector: 'node[subtype="root"]', style: { "background-color": "#0f172a", width: 34, height: 34, "font-size": 11, "font-weight": "bold" } },
        { selector: "node[closed = 1]", style: { "background-opacity": 0.45, "border-style": "dashed", "border-color": "#64748b" } },
        { selector: "node[risk >= 30]", style: { "border-color": "#dc2626", "border-width": 3 } },
        { selector: "edge", style: { width: 1.2, "curve-style": "bezier", "line-color": "#94a3b8", "target-arrow-shape": "triangle", "target-arrow-color": "#94a3b8", "arrow-scale": 0.7 } },
        ...Object.entries(EDGE_COLORS).map(([k, c]) => ({ selector: `edge[kind="${k}"]`, style: { "line-color": c, "target-arrow-color": c } })),
        { selector: 'edge[kind="ancien_dirigeant"], edge[kind="adresse_partagee"]', style: { "line-style": "dashed" } },
        { selector: ".faded", style: { opacity: 0.12 } },
        { selector: ":selected", style: { "border-color": "#f2a600", "border-width": 4 } },
        { selector: "edge.show-label", style: { label: "data(label)", "font-size": 8, color: "#475569", "text-rotation": "autorotate", "text-background-color": "#fff", "text-background-opacity": 1 } },
      ] as any,
      layout: { name: "fcose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 90, randomize: true } as any,
      wheelSensitivity: 0.25,
    });
    cy.on("tap", "node", (evt) => onSelect(evt.target.id()));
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
    return () => cy.destroy();
  }, [graph, onSelect]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.edges().forEach((e) => { e.style("display", filters[e.data("kind")] === false ? "none" : "element"); });
  }, [filters]);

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

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-4 py-2 text-xs">
        <input className="input max-w-56 py-1 text-xs" placeholder="Rechercher un nœud…" value={query} onChange={(e) => setQuery(e.target.value)} />
        {Object.keys(filters).map((k) => (
          <label key={k} className="flex items-center gap-1.5">
            <input type="checkbox" checked={filters[k]} onChange={(e) => setFilters({ ...filters, [k]: e.target.checked })} />
            <span className="inline-block h-0.5 w-4" style={{ background: EDGE_COLORS[k] }} />
            {REL_LABEL[k]}
          </label>
        ))}
        <button className="btn-ghost ml-auto py-1 text-xs" onClick={() => cyRef.current?.fit(undefined, 30)}>Recentrer</button>
      </div>
      <div ref={ref} className="h-[560px] w-full bg-[radial-gradient(#e2e8f0_1px,transparent_1px)] [background-size:16px_16px]" />
      <div className="flex flex-wrap gap-4 border-t border-slate-100 px-4 py-2 text-xs text-slate-600">
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm bg-slate-900" /> Entreprise cible</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm" style={{ background: "#00b894" }} /> Société</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm" style={{ background: "#6a4ce2" }} /> Holding / dirigeant PM</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-full" style={{ background: "#257de0" }} /> Personne</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm border-2 border-red-600" /> Score de risque ≥ 30</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-sm border border-dashed border-slate-500 opacity-60" /> Cessée</span>
        <span className="ml-auto text-slate-400">Cliquer sur un nœud pour ouvrir sa fiche · survol = relations</span>
      </div>
    </div>
  );
}
