/**
 * L'interface et l'API s'endorment en même temps sur l'offre gratuite de Render. Dès que l'interface
 * démarre, elle réveille l'API sans attendre que la page soit chargée dans le navigateur.
 */
export function register() {
  const base = process.env.API_URL?.replace(/\/$/, "");
  if (process.env.NEXT_RUNTIME !== "nodejs" || !base) return;
  fetch(`${base}/api/health`, { cache: "no-store", signal: AbortSignal.timeout(110_000) }).catch(() => {});
}
