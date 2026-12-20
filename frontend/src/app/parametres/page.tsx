"use client";
import { useEffect, useState } from "react";
import useSWR from "swr";
import { API_URL, fetcher } from "@/lib/api";
import AccountsPanel from "@/components/AccountsPanel";

export default function Parametres() {
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => setKey(localStorage.getItem("osint_api_key") || ""), []);
  const { data, error } = useSWR<any>("/api/health", fetcher);
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <h1 className="text-2xl font-semibold">Paramètres</h1>
      <AccountsPanel />
      <div className="card space-y-3 p-5">
        <h2 className="font-semibold">Connexion à l'API</h2>
        <p className="text-sm text-slate-600">API : <code>{API_URL || "proxy intégré (/api)"}</code> — {error ? <span className="text-red-600">injoignable</span> : data ? <span className="text-emerald-700">opérationnelle</span> : "…"}</p>
        <label className="block text-sm">Clé d'accès (seulement si l'API exige API_KEY et que le serveur web ne la transmet pas déjà)</label>
        <div className="flex gap-2">
          <input className="input" type="password" value={key} onChange={(e) => { setKey(e.target.value); setSaved(false); }} />
          <button className="btn-primary" onClick={() => { localStorage.setItem("osint_api_key", key); setSaved(true); }}>Enregistrer</button>
        </div>
        {saved && <p className="text-xs text-emerald-700">Clé enregistrée dans ce navigateur.</p>}
      </div>
    </div>
  );
}
