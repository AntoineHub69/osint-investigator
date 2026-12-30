"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Search, Loader2, Play, Building2, UserRound } from "lucide-react";
import { api } from "@/lib/api";
import PersonSearch from "@/components/PersonSearch";

type Hit = {
  siren: string;
  nom_complet: string;
  etat_administratif: string;
  activite_principale: string;
  date_creation: string;
  adresse: string;
  dirigeants: string[];
};

export default function SearchLauncher({ large = false }: { large?: boolean }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [loading, setLoading] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [depth, setDepth] = useState(2);
  const [press, setPress] = useState(true);
  const [cap, setCap] = useState(0); // 0 : plafond par défaut du serveur
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<"company" | "person">("company");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    const term = q.trim();
    if (term.length < 3 || /^\d{9,14}$/.test(term.replace(/\s/g, ""))) {
      setHits([]);
      return;
    }
    timer.current = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await api<{ results: Hit[] }>(`/api/search?q=${encodeURIComponent(term)}`);
        setHits(res.results);
      } catch (e: any) {
        setError(e.message);
      } finally {
        setLoading(false);
      }
    }, 400);
  }, [q]);

  async function launch(query: string) {
    setLaunching(true);
    setError(null);
    try {
      const inv = await api<{ id: string }>("/api/investigations", {
        method: "POST",
        body: JSON.stringify({ query, depth, options: { press, ...(cap ? { max_entities: cap } : {}) } }),
      });
      router.push(`/investigations/${inv.id}`);
    } catch (e: any) {
      setError(e.message);
      setLaunching(false);
    }
  }

  const isSiren = /^\d{9}(\d{5})?$/.test(q.replace(/\s/g, ""));

  const modeSwitch = (
    <div className="mb-2 inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-sm">
      {([["company", "Entreprise", Building2], ["person", "Personne", UserRound]] as const).map(([k, label, Icon]) => (
        <button key={k} type="button" onClick={() => { setMode(k); setDepth(k === "person" ? 1 : 2); }}
          className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 ${mode === k ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"}`}>
          <Icon className="h-4 w-4" /> {label}
        </button>
      ))}
    </div>
  );

  if (mode === "person") {
    return (
      <div className="w-full">
        {modeSwitch}
        <PersonSearch depth={depth} press={press} />
        <div className="mt-1 flex flex-wrap items-center gap-4 px-1 text-xs text-slate-500">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={press} onChange={(e) => setPress(e.target.checked)} /> Recherche presse
          </label>
          <label className="flex items-center gap-1.5">Cascade
            <select value={Math.min(depth, 2)} onChange={(e) => setDepth(Number(e.target.value))}
              className="rounded border border-slate-200 bg-slate-50 px-1 py-0.5">
              <option value={1}>1 : ses sociétés et leurs codirigeants</option>
              <option value={2}>2 : + mandats des codirigeants</option>
            </select>
          </label>
        </div>
      </div>
    );
  }

  return (
    <div className="w-full">
      {modeSwitch}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (isSiren) launch(q.replace(/\s/g, ""));
          else if (hits[0]) launch(hits[0].siren);
        }}
        className={`card flex items-center gap-3 ${large ? "p-3 md:p-4" : "p-2"}`}
      >
        <Search className="ml-2 h-5 w-5 shrink-0 text-slate-400" />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="SIREN, SIRET ou nom d'entreprise…"
          className={`min-w-0 flex-1 bg-transparent outline-none ${large ? "text-lg" : "text-sm"}`}
          autoFocus={large}
        />
        {loading && <Loader2 className="h-4 w-4 animate-spin text-slate-400" />}
        <select
          value={depth}
          onChange={(e) => setDepth(Number(e.target.value))}
          className="hidden rounded-md border border-slate-200 bg-slate-50 px-2 py-1.5 text-sm sm:block"
          title="Profondeur de la cascade"
        >
          <option value={0}>Profondeur 0</option>
          <option value={1}>Profondeur 1</option>
          <option value={2}>Profondeur 2</option>
          <option value={3}>Profondeur 3</option>
        </select>
        <button className="btn-primary" disabled={launching || (!isSiren && !hits.length)}>
          {launching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
          Investiguer
        </button>
      </form>
      <div className="mt-2 flex flex-wrap items-center gap-4 px-1 text-xs text-slate-500">
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={press} onChange={(e) => setPress(e.target.checked)} /> Recherche presse
        </label>
        <label className="flex items-center gap-1.5" title="Sociétés et personnes collectées au plus. Un plafond plus haut allonge la collecte.">Plafond
          <select value={cap} onChange={(e) => setCap(Number(e.target.value))} className="rounded border border-slate-200 bg-slate-50 px-1 py-0.5">
            <option value={0}>par défaut</option>
            <option value={500}>500 entités</option>
            <option value={1000}>1 000 entités</option>
          </select>
        </label>
        <span>Profondeur : 0 = entreprise seule · 1 = + mandats des dirigeants · 2-3 = sociétés liées en cascade</span>
      </div>
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
      {hits.length > 0 && (
        <ul className="card mt-2 divide-y divide-slate-100 overflow-hidden">
          {hits.map((h) => (
            <li key={h.siren} className="flex flex-col gap-1 px-4 py-3 hover:bg-slate-50 sm:flex-row sm:items-center">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{h.nom_complet}</span>
                  <span className={`badge ${h.etat_administratif === "A" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}`}>
                    {h.etat_administratif === "A" ? "Active" : "Cessée"}
                  </span>
                </div>
                <div className="truncate text-xs text-slate-500">
                  SIREN {h.siren} · NAF {h.activite_principale} · créée le {h.date_creation} · {h.adresse}
                </div>
                {h.dirigeants?.length > 0 && <div className="text-xs text-slate-400">Dirigeants : {h.dirigeants.join(", ")}</div>}
              </div>
              <button className="btn-ghost" onClick={() => launch(h.siren)} disabled={launching}>
                <Play className="h-3.5 w-3.5" /> Investiguer
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
