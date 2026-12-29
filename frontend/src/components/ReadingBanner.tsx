import { BookOpen, Pause } from "lucide-react";

/** Lecture des actes en cours : elle peut durer des heures, et les résultats déjà obtenus restent consultables dessous. */
export default function ReadingBanner({ lecture, paused, log, onOpen }: { lecture: any; paused: boolean; log?: any[]; onOpen: () => void }) {
  const { lus = 0, total = 0, non_lus = 0, en_cours: doc } = lecture || {};
  const seen = lus + non_lus;
  // Tous les actes sont lus : restent les vérifications sur ce qu'ils ont révélé
  const checking = total > 0 && seen >= total && !doc;
  const last = log?.[log.length - 1]?.msg;
  return (
    <div className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-950" role="status">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {paused ? <Pause className="h-4 w-4" /> : <BookOpen className="h-4 w-4" />}
        <b>{paused ? "Lecture des actes en attente de son tour" : checking ? "Actes lus, dernières vérifications" : "Lecture des actes en cours"}</b>
        <span className="tabular-nums">{total ? `${lus} acte(s) lu(s) sur ${total}` : "recensement des dépôts…"}{non_lus ? `, ${non_lus} non obtenu(s)` : ""}</span>
        <button className="ml-auto text-blue-700 underline" onClick={onOpen}>Voir les actes déjà lus</button>
      </div>
      <div className="mt-2 h-2 overflow-hidden rounded-full bg-blue-100">
        <div className="h-full bg-blue-500 transition-all" style={{ width: `${total ? Math.round((seen / total) * 100) : 0}%` }} />
      </div>
      <p className="mt-2 text-xs text-blue-900/80">
        {paused ? "Une autre investigation passe d'abord. La lecture reprendra seule là où elle en est."
          : doc ? `${doc.titre} (${doc.societe})${doc.pages ? `, page ${Math.min(doc.page + 1, doc.pages)} sur ${doc.pages}` : ""}`
          : last}
      </p>
      <p className="mt-1 text-xs text-blue-900/80">
        Les résultats ci-dessous sont provisoires et déjà consultables. Aucune limite de temps : vous pouvez fermer cette page, la lecture continue.
        « Arrêter » garde tout ce qui est lu.
      </p>
    </div>
  );
}
