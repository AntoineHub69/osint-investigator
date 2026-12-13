"use client";
import useSWR from "swr";
import { CheckCircle2, KeyRound, CircleDollarSign, Clock } from "lucide-react";
import { fetcher } from "@/lib/api";

const ACCESS: Record<string, [string, string]> = {
  libre: ["Libre, sans compte", "bg-emerald-50 text-emerald-700"],
  compte_gratuit: ["Compte gratuit requis", "bg-blue-50 text-blue-700"],
  payant: ["Payant", "bg-amber-50 text-amber-800"],
};

export default function Sources() {
  const { data } = useSWR<any>("/api/connectors", fetcher);
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Gestion des sources</h1>
        <p className="mt-1 text-sm text-slate-600">Connecteurs de données, conditions d'accès et limites des offres gratuites. Les identifiants se configurent côté serveur (variables d'environnement).</p>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        {(data?.connectors || []).map((c: any) => {
          const [label, cls] = ACCESS[c.access] || [c.access, ""];
          return (
            <div key={c.id} className="card p-5">
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="font-medium">{c.name}</div>
                  <div className="mt-1 flex flex-wrap gap-2">
                    <span className={`badge ${cls}`}>{c.access === "payant" ? <CircleDollarSign className="mr-1 h-3 w-3" /> : c.access === "compte_gratuit" ? <KeyRound className="mr-1 h-3 w-3" /> : null}{label}</span>
                    {c.configured ? <span className="badge bg-emerald-50 text-emerald-700"><CheckCircle2 className="mr-1 h-3 w-3" /> Opérationnel</span>
                      : <span className="badge bg-slate-100 text-slate-600">Non configuré</span>}
                  </div>
                </div>
              </div>
              <p className="mt-3 text-sm text-slate-600">{c.description}</p>
              <p className="mt-2 text-xs text-slate-500">Limites : {c.limits}</p>
              <div className="mt-2 flex gap-3 text-xs">
                <a className="text-teal-700 hover:underline" href={c.homepage} target="_blank" rel="noreferrer">Site</a>
                {!c.configured && c.signup_url && <a className="text-teal-700 hover:underline" href={c.signup_url} target="_blank" rel="noreferrer">Créer un accès</a>}
              </div>
            </div>
          );
        })}
      </div>
      <div className="card p-5">
        <h2 className="mb-3 font-semibold">Sources prévues</h2>
        <ul className="space-y-2 text-sm">
          {(data?.planned || []).map((p: any) => (
            <li key={p.id} className="flex items-center gap-2"><Clock className="h-4 w-4 text-slate-400" /> {p.name}
              <span className="badge bg-slate-100 text-slate-600">{p.status}</span>
              <span className={`badge ${(ACCESS[p.access] || ["", ""])[1]}`}>{(ACCESS[p.access] || [p.access])[0]}</span></li>
          ))}
        </ul>
      </div>
      <div className="card p-5 text-sm">
        <h2 className="mb-2 font-semibold">Intelligence artificielle</h2>
        {data?.ai?.configured ? <p>Modèle configuré : <b>{data.ai.model}</b></p>
          : <p className="text-slate-600">Aucun modèle configuré : les synthèses sont produites par le moteur déterministe ({data?.ai?.fallback}). Configurez Ollama (local, gratuit) ou une offre gratuite compatible OpenAI pour activer l'IA générative.</p>}
      </div>
    </div>
  );
}
