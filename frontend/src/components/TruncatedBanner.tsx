export type Cut = { plafond: number; maximum: number; societes_ecartees: number; personnes_ecartees: number; au_moins: boolean; societes_non_analysees: number };

export const nextCap = (cut: Cut) => Math.min(cut.plafond * 2, cut.maximum);

/** Avertissement quand le plafond d'entités a arrêté la collecte : le réseau affiché n'est qu'une partie du réseau réel. */
export default function TruncatedBanner({ cut, busy, onRerun }: { cut?: Cut; busy: boolean; onRerun: () => void }) {
  if (!cut) return null;
  const next = nextCap(cut);
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <b>Collecte tronquée au plafond de {cut.plafond} entités.</b> {cut.au_moins ? "Au moins " : ""}{cut.societes_ecartees} société(s) et{" "}
      {cut.personnes_ecartees} personne(s) repérées ont été écartées, {cut.societes_non_analysees} société(s) retenue(s) n&apos;ont pas été analysées.{" "}
      {next > cut.plafond && (
        <button className="underline disabled:opacity-50" disabled={busy} onClick={onRerun} title="Refait toute la collecte, plus longue">
          Relancer avec un plafond de {next}
        </button>
      )}
    </div>
  );
}
