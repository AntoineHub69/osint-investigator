"use client";
import { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { api } from "@/lib/api";

export default function IA() {
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Analyse de document par IA</h1>
        <p className="mt-1 text-sm text-slate-600">Collez le texte d'un acte, d'un jugement, d'un article ou d'un rapport : l'IA en extrait les personnes, sociétés, montants, dates clés, incohérences et pistes. Aucune donnée n'est inventée : seule la matière fournie est analysée.</p>
      </div>
      <form className="card space-y-3 p-5" onSubmit={async (e) => {
        e.preventDefault(); setLoading(true); setErr(null); setRes(null);
        try { const r = await api<any>("/api/ai/analyze", { method: "POST", body: JSON.stringify({ text }) }); if (r.error) setErr(r.error); else setRes(r); }
        catch (x: any) { setErr(x.message); } finally { setLoading(false); }
      }}>
        <textarea className="input h-64 font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} placeholder="Texte du document…" />
        <button className="btn-primary" disabled={loading || text.length < 20}>{loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Analyser</button>
        {err && <p className="text-sm text-amber-700">{err}</p>}
      </form>
      {res?.result && (
        <div className="card space-y-3 p-5 text-sm">
          <div className="text-xs text-slate-400">Moteur : {res.engine} · contenu généré par IA, à vérifier</div>
          {Object.entries(res.result).map(([k, v]) => (
            <div key={k}><div className="font-semibold capitalize">{k.replace(/_/g, " ")}</div>
              <pre className="whitespace-pre-wrap font-sans text-slate-700">{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</pre></div>
          ))}
        </div>
      )}
    </div>
  );
}
