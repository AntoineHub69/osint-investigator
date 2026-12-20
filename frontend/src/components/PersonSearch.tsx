"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, Loader2, Play, Search, UserRound } from "lucide-react";
import { api } from "@/lib/api";

type Societe = { siren: string; nom: string; qualite: string; etat_administratif: string; date_creation: string; date_fermeture: string | null };
type Identite = {
  nom: string; prenoms: string; label: string; date_de_naissance: string | null; naissance: string | null;
  nb_societes: number; nb_actives: number; communes: string[]; societes: Societe[];
};

/** Recherche d'une personne par nom, prénom et (facultatif) mois de naissance, à partir des dirigeants
 * inscrits au Registre national des entreprises. Les homonymes sont présentés séparément. */
export default function PersonSearch({ depth, press }: { depth: number; press: boolean }) {
  const router = useRouter();
  const [nom, setNom] = useState("");
  const [prenom, setPrenom] = useState("");
  const [naissance, setNaissance] = useState(""); // saisie libre : « juillet 1959 », « 07/1959 », « 1959 »
  const [ids, setIds] = useState<Identite[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [launching, setLaunching] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function search(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true); setError(null); setIds(null);
    try {
      const qs = new URLSearchParams({ nom: nom.trim() });
      if (prenom.trim()) qs.set("prenom", prenom.trim());
      if (naissance.trim()) qs.set("date_naissance", naissance.trim());
      const res = await api<{ identites: Identite[] }>(`/api/persons/search?${qs}`);
      setIds(res.identites);
    } catch (x: any) {
      setError(x.message);
    } finally {
      setLoading(false);
    }
  }

  async function launch(person: { nom: string; prenoms: string; date_naissance: string | null }, key: string) {
    setLaunching(key); setError(null);
    try {
      const label = `${person.prenoms || ""} ${person.nom.toUpperCase()}`.trim();
      const inv = await api<{ id: string }>("/api/investigations", {
        method: "POST",
        body: JSON.stringify({ query: label, depth: Math.min(depth, 2), options: { press, mode: "person", person } }),
      });
      router.push(`/investigations/${inv.id}`);
    } catch (x: any) {
      setError(x.message);
      setLaunching(null);
    }
  }

  const titleCase = (s: string) => s.toLowerCase().replace(/(^|[\s-])\p{L}/gu, (m) => m.toUpperCase());

  return (
    <div className="w-full">
      <form onSubmit={search} className="card grid gap-2 p-3 sm:grid-cols-[1fr_1fr_auto_auto] sm:items-end">
        <label className="text-xs text-slate-500">Nom
          <input className="input mt-1" value={nom} onChange={(e) => setNom(e.target.value)} placeholder="Ex. : Chabassol" required minLength={2} autoFocus />
        </label>
        <label className="text-xs text-slate-500">Prénom
          <input className="input mt-1" value={prenom} onChange={(e) => setPrenom(e.target.value)} placeholder="Ex. : Christophe" />
        </label>
        <label className="text-xs text-slate-500">Né(e) en (facultatif)
          <input className="input mt-1" value={naissance} onChange={(e) => setNaissance(e.target.value)} placeholder="Ex. : juillet 1959 ou 07/1959" />
        </label>
        <button className="btn-primary h-10" disabled={loading || nom.trim().length < 2}>
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />} Rechercher
        </button>
      </form>
      <p className="mt-2 px-1 text-xs text-slate-500">
        Mandats issus du Registre national des entreprises (INPI). Le mois et l'année de naissance permettent d'écarter les homonymes.
      </p>
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}

      {ids && ids.length === 0 && (
        <div className="card mt-2 p-4 text-sm text-slate-600">
          Aucun dirigeant trouvé à ce nom{naissance ? " avec cette date de naissance" : ""}. Vérifiez l'orthographe, ou essayez sans prénom
          (le registre peut contenir un autre premier prénom).
        </div>
      )}

      {ids && ids.length > 1 && (
        <div className="mt-2 flex gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            <b>{ids.length} personnes différentes</b> portent ce nom (dates de naissance différentes au registre). Choisissez la bonne :
            chaque investigation ne retient que les mandats de la personne choisie.
          </span>
        </div>
      )}

      {ids && ids.length > 0 && (
        <ul className="card mt-2 divide-y divide-slate-100 overflow-hidden">
          {ids.map((g) => {
            const key = `${g.nom}|${g.prenoms}|${g.date_de_naissance}`;
            return (
              <li key={key} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-start">
                <UserRound className="mt-0.5 hidden h-5 w-5 shrink-0 text-slate-400 sm:block" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium">
                    {titleCase(g.prenoms || "")} {g.nom}
                    <span className="ml-2 text-sm font-normal text-slate-500">
                      {g.naissance ? `né(e) en ${g.naissance}` : "date de naissance non publiée"}
                    </span>
                  </div>
                  <div className="text-xs text-slate-500">
                    {g.nb_societes} société(s) dont {g.nb_actives} active(s){g.communes.length ? ` · ${g.communes.join(", ")}` : ""}
                  </div>
                  <ul className="mt-1 space-y-0.5 text-xs text-slate-600">
                    {g.societes.slice(0, 5).map((s) => (
                      <li key={s.siren}>
                        {s.nom} <span className="text-slate-400">({s.qualite || "dirigeant"} · SIREN {s.siren}{s.etat_administratif === "C" ? " · fermée" : ""})</span>
                      </li>
                    ))}
                    {g.societes.length > 5 && <li className="text-slate-400">+ {g.societes.length - 5} autres</li>}
                  </ul>
                </div>
                <button className="btn-primary shrink-0" disabled={!!launching}
                  onClick={() => launch({ nom: g.nom, prenoms: titleCase(g.prenoms || prenom), date_naissance: g.date_de_naissance }, key)}>
                  {launching === key ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />} Investiguer
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {ids && ids.length > 0 && !naissance && (
        <div className="mt-2 px-1 text-xs text-slate-500">
          Vous ne connaissez pas la date de naissance ?{" "}
          <button className="underline hover:text-slate-800" disabled={!!launching}
            onClick={() => launch({ nom: nom.trim(), prenoms: titleCase(prenom.trim()), date_naissance: null }, "all")}>
            Investiguer tous les homonymes ensemble
          </button>{" "}
          (déconseillé : les mandats de personnes différentes seront mélangés et signalés comme « à confirmer »).
        </div>
      )}
    </div>
  );
}
