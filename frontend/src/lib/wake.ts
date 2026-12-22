/**
 * Réveil de l'API : l'offre gratuite de Render met le service en veille après 15 min d'inactivité,
 * et la première requête attend alors environ une minute. Une seule boucle de réveil est partagée
 * par toute la page ; l'état est affiché par <WakeBanner />.
 */
export type WakeState = "idle" | "waking" | "failed";

const FRESH_MS = 10 * 60_000; // en dessous, l'API ne peut pas s'être mise en veille
const BANNER_DELAY_MS = 3_000; // une API éveillée répond avant : pas de bandeau
const RETRY_MS = 3_000;
const MAX_WAIT_MS = 3 * 60_000;

let state: WakeState = "idle";
let lastOk = 0;
let pending: Promise<boolean> | null = null;
const listeners = new Set<() => void>();

function setState(next: WakeState) {
  if (state === next) return;
  state = next;
  listeners.forEach((l) => l());
}

export const getWakeState = () => state;
export function subscribeWake(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** À appeler dès que l'API elle-même a répondu, quel que soit le statut. */
export function markAwake() {
  lastOk = Date.now();
  setState("idle");
}

export const isFresh = () => Date.now() - lastOk < FRESH_MS;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Interroge /api/health jusqu'à ce que l'API réponde. Faux si elle reste muette après 3 minutes. */
export function wakeApi(healthUrl: string): Promise<boolean> {
  if (pending) return pending;
  const run = async () => {
    const banner = setTimeout(() => setState("waking"), BANNER_DELAY_MS);
    const deadline = Date.now() + MAX_WAIT_MS;
    try {
      while (Date.now() < deadline) {
        try {
          const res = await fetch(healthUrl, { cache: "no-store" });
          if (res.ok) {
            clearTimeout(banner);
            markAwake();
            return true;
          }
        } catch {} // réseau coupé ou service en démarrage : nouvel essai
        await sleep(RETRY_MS);
      }
      setState("failed");
      return false;
    } finally {
      clearTimeout(banner);
      pending = null;
    }
  };
  pending = run();
  return pending;
}
