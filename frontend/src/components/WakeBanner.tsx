"use client";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Loader2 } from "lucide-react";
import { getWakeState, subscribeWake } from "@/lib/wake";

export default function WakeBanner() {
  const state = useSyncExternalStore(subscribeWake, getWakeState, () => "idle" as const);
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (state !== "waking") return;
    const start = Date.now();
    setSeconds(0);
    const t = setInterval(() => setSeconds(Math.round((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(t);
  }, [state]);

  if (state === "idle") return null;
  if (state === "failed") {
    return (
      <div role="alert" className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
        <span className="flex-1">Le serveur ne répond pas après 3 minutes d'attente. Il est peut-être en cours de redéploiement ou arrêté.</span>
        <button className="btn-ghost" onClick={() => window.location.reload()}>Réessayer</button>
      </div>
    );
  }
  return (
    <div role="status" className="mb-4 flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
      <span className="flex-1">
        Le serveur se réveille après une période d'inactivité : comptez environ une minute.
        La page se mettra à jour toute seule.
      </span>
      <span aria-hidden className="tabular-nums">{seconds} s</span>
    </div>
  );
}
