import { dateFr } from "@/lib/api";

const STATE: Record<string, [string, string]> = {
  a_jour: ["À jour", "bg-emerald-50 text-emerald-700"], copie: ["Copie", "bg-amber-100 text-amber-800"],
  partiel: ["Partiel", "bg-amber-100 text-amber-800"], indisponible: ["Indisponible", "bg-red-50 text-red-700"],
  non_configure: ["Non configuré", "bg-slate-100 text-slate-700"],
};

/** Avertissement en tête de dossier quand une source a manqué : son silence ne vaut pas vérification. */
export function DegradedBanner({ sources, onOpen }: { sources?: any[]; onOpen: () => void }) {
  const names = (st: string) => (sources || []).filter((s) => s.statut === st).map((s) => st === "copie" ? `${s.nom} (copie du ${dateFr(s.copie_du)})` : s.nom).join(", ");
  const parts = [["Sans réponse", names("indisponible")], ["Réponses partielles", names("partiel")], ["Copies antérieures", names("copie")]].filter(([, v]) => v);
  if (!parts.length) return null;
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <b>Certaines sources étaient en panne pendant la collecte.</b> {parts.map(([k, v]) => `${k} : ${v}.`).join(" ")}{" "}
      <button className="underline" onClick={onOpen}>État des sources</button>
    </div>
  );
}

export default function SourcesState({ sources }: { sources?: any[] }) {
  if (!sources?.length) return null;
  return (
    <div className="card overflow-x-auto">
      <table className="w-full">
        <thead><tr><th className="th">État des sources pendant la collecte</th><th className="th">État</th><th className="th text-right">Réponses</th><th className="th text-right">Échecs</th><th className="th">Dernière erreur</th></tr></thead>
        <tbody>
          {sources.map((s) => (
            <tr key={s.id}>
              <td className="td">{s.nom}</td>
              <td className="td whitespace-nowrap"><span className={`badge ${STATE[s.statut][1]}`}>{STATE[s.statut][0]}{s.copie_du ? ` du ${dateFr(s.copie_du)}` : ""}</span></td>
              <td className="td text-right tabular-nums">{s.ok === undefined ? "" : s.ok + s.copies}</td>
              <td className="td text-right tabular-nums">{s.echecs ?? ""}</td>
              <td className="td max-w-md break-words text-xs text-slate-600">{s.erreur || ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
