"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Lock, Loader2, ScanSearch } from "lucide-react";
import { api } from "@/lib/api";

export default function Page() {
  return <Suspense fallback={null}><Login /></Suspense>;
}

function Login() {
  const search = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
      const next = search.get("next");
      window.location.href = next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="flex min-h-[70vh] items-center justify-center">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4 p-6">
        <div className="flex items-center gap-2 text-lg font-semibold"><ScanSearch className="h-6 w-6 text-teal-600" /> OSINT Investigator</div>
        <p className="text-sm text-slate-500">Connectez-vous pour accéder aux investigations.</p>
        <label className="block text-sm">E-mail
          <input className="input mt-1" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="block text-sm">Mot de passe
          <input className="input mt-1" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {err && <p className="text-sm text-red-700">{err}</p>}
        <button className="btn-primary w-full justify-center" disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lock className="h-4 w-4" />} Se connecter
        </button>
      </form>
    </div>
  );
}
