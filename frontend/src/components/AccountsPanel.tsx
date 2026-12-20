"use client";
import { useState } from "react";
import useSWR from "swr";
import { Trash2, UserPlus } from "lucide-react";
import { api, dateFr, fetcher } from "@/lib/api";

export default function AccountsPanel() {
  const { data: me } = useSWR<any>("/api/auth/me", fetcher);
  const isAdmin = !!me?.user?.is_admin;
  const { data: users, mutate } = useSWR<any[]>(isAdmin ? "/api/users" : null, fetcher);
  const [form, setForm] = useState({ email: "", name: "", password: "", is_admin: false });
  const [pw, setPw] = useState({ current: "", new: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const act = (f: () => Promise<any>, ok: string) => async (e?: React.FormEvent) => {
    e?.preventDefault(); setMsg(null);
    try { await f(); setMsg(ok); } catch (err: any) { setMsg(err.message); }
  };

  if (!me) return null;
  if (!me.auth_enabled)
    return (
      <div className="card space-y-2 p-5 text-sm">
        <h2 className="font-semibold">Comptes et mot de passe</h2>
        <p className="text-slate-600">L'application est actuellement <b>ouverte à toute personne qui connaît son adresse</b>. Pour la protéger par mot de passe,
          ajoutez dans Render, service <code>osint-api</code>, rubrique Environment, les variables <code>ADMIN_EMAIL</code> (votre e-mail) et
          <code> ADMIN_PASSWORD</code> (10 caractères minimum), puis redéployez. Vous pourrez ensuite créer ici les comptes des autres utilisateurs.</p>
      </div>
    );
  return (
    <div className="space-y-6">
      {msg && <div className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm">{msg}</div>}
      <form className="card space-y-3 p-5" onSubmit={act(async () => { await api("/api/auth/password", { method: "POST", body: JSON.stringify(pw) }); setPw({ current: "", new: "" }); }, "Mot de passe modifié.")}>
        <h2 className="font-semibold">Mon compte : {me.user?.email}</h2>
        <div className="grid gap-2 sm:grid-cols-2">
          <input className="input" type="password" placeholder="Mot de passe actuel" autoComplete="current-password" required value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} />
          <input className="input" type="password" placeholder="Nouveau mot de passe (10 caractères min.)" autoComplete="new-password" minLength={10} required value={pw.new} onChange={(e) => setPw({ ...pw, new: e.target.value })} />
        </div>
        <button className="btn-primary">Changer mon mot de passe</button>
      </form>
      {isAdmin && (
        <div className="card space-y-4 p-5">
          <h2 className="font-semibold">Comptes utilisateurs</h2>
          <table className="w-full">
            <thead><tr><th className="th">E-mail</th><th className="th">Nom</th><th className="th">Rôle</th><th className="th">Dernière connexion</th><th className="th"></th></tr></thead>
            <tbody>
              {(users || []).map((u) => (
                <tr key={u.id}>
                  <td className="td">{u.email}</td><td className="td">{u.name}</td>
                  <td className="td">{u.is_admin ? "Administrateur" : "Utilisateur"}</td>
                  <td className="td">{u.last_login_at ? dateFr(u.last_login_at) : "—"}</td>
                  <td className="td text-right">
                    {u.id !== me.user.id && (
                      <button className="text-red-600 hover:text-red-800" title="Supprimer"
                        onClick={act(async () => { if (!confirm(`Supprimer le compte ${u.email} ?`)) return; await api(`/api/users/${u.id}`, { method: "DELETE" }); mutate(); }, "Compte supprimé.")}>
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <form className="grid gap-2 sm:grid-cols-2" onSubmit={act(async () => { await api("/api/users", { method: "POST", body: JSON.stringify(form) }); setForm({ email: "", name: "", password: "", is_admin: false }); mutate(); }, "Compte créé. Communiquez le mot de passe à la personne.")}>
            <input className="input" type="email" placeholder="E-mail" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            <input className="input" placeholder="Nom" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <input className="input" type="password" placeholder="Mot de passe (10 caractères min.)" minLength={10} required autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.is_admin} onChange={(e) => setForm({ ...form, is_admin: e.target.checked })} /> Administrateur</label>
            <button className="btn-primary sm:col-span-2"><UserPlus className="h-4 w-4" /> Ajouter le compte</button>
          </form>
          <p className="text-xs text-slate-500">Tous les comptes voient les mêmes investigations. Seuls les administrateurs gèrent les comptes.</p>
        </div>
      )}
    </div>
  );
}
