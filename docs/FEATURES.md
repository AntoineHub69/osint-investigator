# Suivi des fonctionnalités

Légende : ✅ opérationnel et testé · 🟡 développé, dépend d'un compte gratuit à créer · ⏳ prévu

## A. Recherche d'entreprises
- ✅ Recherche par SIREN / SIRET / dénomination avec autocomplétion
- ✅ Identification juridique (forme, NAF, création, état, catégorie, effectif, TVA, siège)
- 🟡 Historique complet des établissements et des périodes Sirene (clé INSEE)
- ✅ Dirigeants actuels (RNE) ; ✅ anciens dirigeants reconstitués depuis le BODACC
- 🟡 Composition détaillée RNE (compte INPI) · bénéficiaires effectifs : accès restreint par la loi (voir SOURCES.md)
- ✅ Entreprises « non diffusibles » (Sirene) : aucun plantage, encart explicatif, repli légal sur le BODACC
  (dénomination, forme, adresse, composition publiée) et sur le RNE INPI si configuré (dirigeants avec mois de naissance, actes)
- ✅ Historique des modifications (annonces BODACC : administration, siège, capital, CAC)

## B. Connecteurs
- ✅ Annuaire des entreprises · ✅ BODACC · ✅ Ratios INPI/BCE · ✅ GDELT presse · ✅ Google Actualités (presse française, plusieurs années)
- 🟡 INSEE Sirene · 🟡 INPI RNE · 🟡 Judilibre · ✅ architecture d'extension (Pappers prêt, désactivé)
- ✅ AMF (sanctions et transactions) · ✅ Registre national des gels des avoirs · ✅ DECP (marchés publics)
- ✅ BOAMP (avis d'attribution) · ❌ ACPR (site fermé aux accès automatisés : lien direct) · 🟡 BALO (compte PISTE) · ⏳ Légifrance · ⏳ HATVP · ❌ Bénéficiaires effectifs (accès réservé par la loi)

## C. Investigation en cascade
- ✅ Mandats des dirigeants (nom + prénom + mois de naissance, contrôle d'homonymie)
- ✅ Holdings et sociétés liées via dirigeants personnes morales
- ✅ Adresses partagées (géographique + adresse normalisée)
- ✅ Gouvernance dans le temps, procédures collectives (y compris sociétés liées)
- ✅ Profondeur configurable (0-3), plafond d'entités, déduplication, journal, traçabilité SHA-256
- ✅ Collecte parallèle (4 simultanées, quotas par hôte respectés), progression et journal par société
- ✅ Délai maximal par appel (90 s) et budget de cascade (15 min) : conclusion avec les données obtenues
- ✅ Bouton « Arrêter » (et « Tout arrêter ») : résultats partiels conservés, red flags et synthèse calculés
- ✅ Après un redémarrage du serveur, les investigations interrompues passent en « Erreur » (pas de relance automatique, pour éviter les boucles) ; bouton « Relancer » disponible
- ✅ Chaque investigation et chaque rapport PDF s'exécutent dans un processus séparé : un manque de mémoire n'arrête que cette tâche, jamais l'API ; les investigations en file d'attente sont relancées après un redémarrage
- ✅ Sobriété mémoire (Render Free 512 Mo) : client HTTP partagé, réponses lues en flux et plafonnées, JSON INPI analysé en flux (ijson), 100 établissements INSEE max, 1 investigation à la fois (file d'attente), gc entre les niveaux
- ✅ Limitation par adresse IP pour l'accès public : 15 investigations/h, 30 recherches/min, 20 requêtes IA/h (réglables)

## D. Audit financier
- ✅ 5 derniers exercices : CA, marge brute, EBE, EBIT, résultat net, marges, endettement, autonomie financière,
  liquidité, BFR, délais clients/fournisseurs, CAF, effectifs, CA par salarié, TCAM
- ✅ Comparaison pluriannuelle, graphiques, bilans sociaux / consolidés non mélangés, détection de doublons de source
- ✅ Tendances pluriannuelles : sens de chaque indicateur (hausse/baisse continue ou irrégulière), lecture favorable/défavorable
- ✅ Comparaison sectorielle : sociétés actives de même NAF et de taille voisine (Annuaire), derniers comptes publics (ratios INPI/BCE),
  CA entre 1/5 et 5 fois celui de la cible ; médiane, quartiles et position pour 10 ratios ; minimum 8 comparables
- 🟡 Montants absolus de capitaux propres / trésorerie / dette (PDF INPI)
- 🟡 Lecture des actes et comptes déposés (compte INPI), y compris numérisés : OCR Tesseract (français), mentions
  « montant contre parts / actions » (cessions, apports, augmentations et réductions de capital, souscriptions), société citée
  (nom, SIREN). Onglet « Actes » ; lecture à la demande depuis l'onglet Documents ; PDF d'origine consultable à la page citée
- ✅ Écriture manuscrite et lecture incertaine (confiance OCR faible, zones écrites non reconnues : manuscrit, signature, tampon)
  rangées à part « À vérifier à la main », avec extrait et lien vers la page du PDF ; jamais utilisées dans le graphe, les red flags
  ou la synthèse

## E. Cartographie
- ✅ Graphe Cytoscape interactif, filtres par type de lien, recherche, survol, nœuds cliquables vers les fiches

## F. Judiciaire et presse
- ✅ Presse et web : recherche automatique sur l'entreprise, son SIREN, ses dirigeants ou la personne étudiée ; articles dédoublonnés, notés par pertinence (0-100) et séparés en « rattachés à la cible », « nom exact à vérifier » et « homonymes possibles » ; liens de recherche web préremplis ; onglet dédié et section du rapport PDF
- ✅ Presse avec qualification et risque d'homonymie · 🟡 décisions Judilibre
- ✅ Distinction condamnation définitive / procédure en cours / mention médiatique

## G. Red flags (20 règles, justificatifs + sources + confiance)
- ✅ Procédures collectives (cible et liées), radiation, turnover des dirigeants, changements de CAC,
  transferts de siège, absence de dépôt des comptes, multi-mandats, dirigeants de sociétés défaillantes,
  domiciliation de masse, structure complexe / circulaire, chute du CA, pertes récurrentes, autonomie faible,
  endettement élevé, incohérence CA/effectif, société récente à CA élevé, anomalies chronologiques,
  presse négative, décisions de justice

## H. IA
- ✅ Synthèse, questions-réponses sur l'investigation, analyse de document (compatible Ollama / Groq / OpenRouter)
- ✅ Repli déterministe sans IA (synthèse + hypothèses d'investigation)

## I. Rapport PDF
- ✅ 10 sections + annexe de traçabilité (URL, date, SHA-256)
- ✅ Cartographie sur une page paysage : disposition par forces, 90 entités (les plus proches, risquées et connectées), sociétés cessées, légende complète
- ✅ Pistes détaillées : tous les constats datés avec liens, reprises, chronologie de gouvernance, parcours des dirigeants, BFR et dettes fiscales, reste à vérifier, accès directs
- ✅ Sanctions et gels des avoirs, tendances pluriannuelles et comparaison sectorielle

## Interface
- ✅ Tableau de bord, recherche centrale, gestion des investigations, fiches entreprise et personne,
  cartographie, graphiques financiers, chronologie, bibliothèque documentaire, sources, rapports, paramètres
- ✅ Responsive

## Plateforme
- ✅ Docker Compose, blueprint Render, tests automatisés (9)
- ✅ Comptes protégés par mot de passe (administrateur créé par ADMIN_EMAIL / ADMIN_PASSWORD, gestion des comptes dans Paramètres) · ⏳ file de tâches dédiée · ⏳ migrations Alembic · ✅ CI GitHub Actions (tests backend + build frontend)


## Audit des comptes et actes déposés (INPI RNE)
- ✅ Comptes saisis (liasse) : charges exceptionnelles de gestion (dons, libéralités, pénalités), confidentialité (y compris rapport du CAC confidentiel), exercices de durée atypique, dépôts tardifs
- ✅ Texte des 2 derniers comptes publics (PDF, sans OCR) : rapport du CAC présent ou absent, réserves, refus de certifier, continuité d'exploitation, bloc de signature ou signature électronique, mentions de dons / mécénat / conventions réglementées / comptes courants d'associés
- ✅ CAC absent alors que 2 des 3 seuils légaux sont dépassés (4 M€ de bilan, 8 M€ de CA, 50 salariés)
- ⏳ OCR des documents numérisés (trop gourmand pour l'offre gratuite 512 Mo)


## Pistes d'investigation (automatisées)
1. ✅ Jugements de procédure collective du réseau (nature, tribunal, mandataires) et reprises d'actifs (plan de cession, vente de fonds) par une société liée — ⏳ copie des jugements : greffe
2. ✅ Chronologie des nominations (BODACC + actes RNE), mandats courts, changements dans les 6 mois avant un jugement — ⏳ lecture des PV : manuelle
3. ✅ Dépôt des comptes par exercice : public, confidentiel, publié au BODACC ou aucune trace — ⏳ injonction de déposer : greffe
4. ✅ Parcours des dirigeants : mandats, sociétés cessées ou éphémères, procédures, sanctions personnelles publiées au BODACC (faillite personnelle, interdiction de gérer) — ⏳ fichier des interdits de gérer : non public
5. ✅ BFR et dettes fiscales et sociales depuis les comptes saisis INPI — ⏳ privilèges Trésor/URSSAF : greffe (payant)
6. ✅ Marchés publics (DECP, titulaire principal) — ✅ sanctions AMF et gels des avoirs criblés automatiquement · ⏳ ACPR


## Sanctions (criblage automatique)
- ✅ Liste complète des décisions de la Commission des sanctions de l'AMF et des transactions homologuées, croisée avec
  la cible, les sociétés liées et les dirigeants ; décision PDF en lien ; homonymie « faible » si la dénomination exacte
  est citée, « moyenne » pour un nom plus long (filiale) ou une personne (l'AMF ne publie pas la date de naissance)
- ✅ Registre national des gels des avoirs (DG Trésor, open data) : correspondance exacte du nom, puis contrôle du prénom
  et du mois de naissance ; une date divergente écarte l'homonyme
- ✅ Red flags `SANCTION_AMF` et `GEL_AVOIRS`, documents « sanction » dans la bibliothèque

## Comparaison de deux investigations
- ✅ Page « Comparer » : sociétés communes (SIREN), personnes communes (nom + prénom + mois de naissance),
  homonymes possibles (date manquante d'un côté), adresses de siège communes
- ✅ Pour chaque lien, chemin le plus court vers chacune des deux cibles (la « passerelle » entre les réseaux)
- ✅ Commissaires aux comptes communs signalés comme liens faibles


## Surveillance
- ✅ Entreprises suivies (page « Surveillance », bouton « Surveiller » sur une investigation)
- ✅ Alertes : changement de dirigeants (arrivées et départs), cessation, procédure collective, conciliation, radiation, nouvelle annonce BODACC
- ✅ Vérification quotidienne par GitHub Actions (gratuit, compatible avec la mise en veille de Render) et à la demande
- 🟡 E-mails d'alerte : serveur SMTP à configurer (Brevo gratuit)
