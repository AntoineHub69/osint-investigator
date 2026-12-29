import { Loader2 } from "lucide-react";

const MAP: Record<string, [string, string]> = {
  pending: ["En attente", "bg-slate-100 text-slate-700"],
  running: ["En cours", "bg-blue-50 text-blue-700"],
  done: ["Terminée", "bg-emerald-50 text-emerald-700"],
  error: ["Erreur", "bg-red-50 text-red-700"],
  stopped: ["Arrêtée", "bg-slate-200 text-slate-700"],
};

export default function StatusBadge({ status, progress, lecture }: { status: string; progress?: number; lecture?: any }) {
  if (lecture && (status === "running" || status === "pending")) {
    return (
      <span className="badge gap-1 bg-blue-50 text-blue-700" title="Résultats consultables, la lecture des actes se poursuit">
        {status === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
        {status === "running" ? "Lecture des actes" : "Lecture en pause"} {lecture.lus ?? 0}/{lecture.total ?? "?"}
      </span>
    );
  }
  const [label, cls] = MAP[status] || [status, "bg-slate-100"];
  return (
    <span className={`badge gap-1 ${cls}`}>
      {status === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
      {label}
      {status === "running" && progress !== undefined ? ` ${progress} %` : ""}
    </span>
  );
}
