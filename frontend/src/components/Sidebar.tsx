"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import useSWR from "swr";
import { api, fetcher } from "@/lib/api";
import { LogOut, LayoutDashboard, FileSearch, FolderSearch, Database, Sparkles, Settings, ScanSearch, GitCompare, Bell, History } from "lucide-react";
import clsx from "clsx";

const NAV = [
  { href: "/", label: "Tableau de bord", icon: LayoutDashboard },
  { href: "/investigations", label: "Investigations", icon: FolderSearch },
  { href: "/comparer", label: "Comparer", icon: GitCompare },
  { href: "/surveillance", label: "Surveillance", icon: Bell },
  { href: "/actes", label: "Actes lus", icon: FileSearch },
  { href: "/changements", label: "Changements", icon: History },
  { href: "/sources", label: "Sources", icon: Database },
  { href: "/ia", label: "Analyse IA", icon: Sparkles },
  { href: "/parametres", label: "Paramètres", icon: Settings },
];

export default function Sidebar() {
  const path = usePathname();
  const { data: me } = useSWR<any>("/api/auth/me", fetcher);
  if (path.startsWith("/connexion")) return null;
  return (
    <aside className="flex shrink-0 flex-row items-center gap-1 overflow-x-auto bg-slate-950 px-3 py-2 text-slate-300 md:sticky md:top-0 md:h-screen md:w-60 md:flex-col md:items-stretch md:px-4 md:py-6">
      <Link href="/" className="mr-4 flex items-center gap-2 px-2 text-white md:mb-8 md:mr-0">
        <ScanSearch className="h-6 w-6 text-teal-400" />
        <span className="whitespace-nowrap text-base font-semibold tracking-tight">OSINT Investigator</span>
      </Link>
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = href === "/" ? path === "/" : path.startsWith(href);
        return (
          <Link
            key={href}
            href={href}
            className={clsx(
              "flex items-center gap-3 whitespace-nowrap rounded-lg px-3 py-2 text-sm transition",
              active ? "bg-slate-800 text-white" : "hover:bg-slate-900 hover:text-white"
            )}
          >
            <Icon className="h-4 w-4" />
            <span className="hidden sm:inline">{label}</span>
          </Link>
        );
      })}
      {me?.user && (
        <div className="ml-auto flex items-center gap-2 px-2 text-xs text-slate-400 md:ml-0 md:mt-auto">
          <span className="hidden truncate md:inline" title={me.user.email}>{me.user.name || me.user.email}</span>
          <button className="rounded p-1 hover:bg-slate-800 hover:text-white" title="Se déconnecter"
            onClick={async () => { await api("/api/auth/logout", { method: "POST" }); window.location.href = "/connexion"; }}>
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      )}
      <div className={`${me?.user ? "mt-3" : "mt-auto"} hidden px-2 text-xs text-slate-500 md:block`}>
        Sources publiques et ouvertes uniquement. Chaque donnée est tracée jusqu'à sa source.
      </div>
    </aside>
  );
}
