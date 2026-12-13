import { ShieldAlert } from "lucide-react";

export default function NonDiffusible({ data }: { data: any }) {
  const ident = data?.identite || {};
  if (!ident.non_diffusible) return null;
  const legal = data?.identite_legale;
  const rne = data?.rne;
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
      <div className="flex items-center gap-2 font-semibold"><ShieldAlert className="h-4 w-4" /> Entreprise « non diffusible » au répertoire Sirene</div>
      <p className="mt-1">
        Elle a exercé son droit d'opposition à la diffusion de ses données personnelles (art. A123-96 du code de commerce) :
        l'INSEE masque l'adresse et l'identité des personnes physiques dans les répertoires publics. Ce masquage n'est pas
        contourné. La plateforme bascule sur les sources légales qui restent publiques : les annonces du <b>BODACC</b> et le
        <b> RNE de l'INPI</b> (si un compte est configuré).
      </p>
      {legal && (
        <p className="mt-2">
          Selon le BODACC (annonce du {legal.date_annonce}) : <b>{legal.denomination}</b>
          {legal.forme_juridique ? `, ${legal.forme_juridique}` : ""}{legal.adresse ? `, ${legal.adresse}` : ""}.{" "}
          {legal.url && <a href={legal.url} target="_blank" rel="noreferrer" className="underline">Voir l'annonce</a>}
        </p>
      )}
      <p className="mt-2 text-xs">
        {rne ? `RNE (INPI) consulté : ${rne.dirigeants?.length || 0} pouvoir(s) récupéré(s).`
          : "RNE (INPI) non consulté : configurez INPI_USERNAME / INPI_PASSWORD pour récupérer dirigeants (avec mois de naissance) et actes."}
      </p>
    </div>
  );
}
