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
- ✅ AMF (sanctions et transactions) · ✅ Registre national des gels des avoirs · ✅ Sanctions financières de l'UE (liste consolidée) · ✅ DECP (marchés publics)
- ✅ Offshore Leaks (ICIJ) : sociétés et personnes du dossier, homonymie signalée, onglet dédié et PDF
- ✅ BOAMP (avis d'attribution) · ❌ ACPR (site fermé aux accès automatisés : lien direct) · 🟡 BALO (compte PISTE) · ⏳ Légifrance · ✅ HATVP (répertoire des représentants d'intérêts) · ✅ Répertoire national des élus · ❌ Bénéficiaires effectifs (accès réservé par la loi)

## C. Investigation en cascade
- ✅ Mandats des dirigeants (nom + prénom + mois de naissance, contrôle d'homonymie)
- ✅ Holdings et sociétés liées via dirigeants personnes morales
- ✅ Adresses partagées : sociétés géocodées au même point (10 m) et adresse normalisée identique (compléments « bureau », « chez » ignorés) ; domiciliataire (NAF 82.11Z) ou centre de domiciliation repéré ; sociétés voisines ayant un dirigeant commun ou du même nom de famille
- ✅ Gouvernance dans le temps, procédures collectives (y compris sociétés liées)
- ✅ Profondeur configurable (0-3), plafond d'entités, déduplication, journal, traçabilité SHA-256
- ✅ Collecte parallèle (4 simultanées, quotas par hôte respectés), progression et journal par société
- ✅ Délai maximal par appel (90 s), sans limite de temps pour la cascade ni pour la lecture des actes
- ✅ Premiers résultats consultables avant la lecture des actes, qui se poursuit en arrière-plan : avancement affiché, pause au
  profit d'une nouvelle investigation, reprise après coupure, puis contrôle des sociétés et personnes révélées par les actes
- ✅ Bouton « Arrêter » (et « Tout arrêter ») : résultats partiels conservés, red flags et synthèse calculés
- ✅ Après un redémarrage du serveur, les investigations interrompues reprennent seules à la première étape inachevée, sans relire les actes déjà lus ; erreur après 3 reprises sans avancée ; bouton « Reprendre » après un arrêt ou une erreur
- ✅ Score de risque global de 0 à 100, avec les points apportés par chaque signal ; « incomplet » si une source essentielle manquait
- ✅ État de chaque source (à jour, copie datée, partiel, indisponible) dans l'interface et le PDF ; durée de cache réglable par source
- ✅ Chaque investigation et chaque rapport PDF s'exécutent dans un processus séparé : un manque de mémoire n'arrête que cette tâche, jamais l'API ; les investigations en file d'attente sont relancées après un redémarrage
- ✅ Une donnée inexploitable n'interrompt que le contrôle concerné, signalé « non effectué » dans l'interface et le PDF
- ✅ Une page de maintenance ou une réponse coupée, servies avec un statut 200, comptent comme une panne et jamais comme « aucun résultat »
- ✅ Sobriété mémoire (Render Free 512 Mo) : client HTTP partagé, réponses lues en flux et plafonnées, JSON INPI analysé en flux (ijson), 100 établissements INSEE max, 1 investigation à la fois (file d'attente), gc entre les niveaux
- ✅ Limitation par adresse IP pour l'accès public : 15 investigations/h, 30 recherches/min, 20 requêtes IA/h (réglables)

## D. Audit financier
- ✅ 5 derniers exercices : CA, marge brute, EBE, EBIT, résultat net, marges, endettement, autonomie financière,
  liquidité, BFR, délais clients/fournisseurs, CAF, effectifs, CA par salarié, TCAM
- ✅ Comparaison pluriannuelle, graphiques, bilans sociaux / consolidés non mélangés, détection de doublons de source
- 🟡 Lecture guidée du bilan (comptes INPI) : fonds de roulement, besoin en fonds de roulement, trésorerie nette, liquidité, solvabilité,
  endettement, chacun expliqué, puis constats en clair ; contrôle de l'égalité actif/passif et de l'option de confidentialité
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

- ✅ Faits tirés des actes : répartition du capital (total recoupé avec le nombre de titres), cessions (cédant, cessionnaire, prix,
  date), associés présents en assemblée et leur représentant, nominations et fins de mandat, filiales avec pourcentage, autres
  mandats déclarés, sociétés citées par SIREN, clauses de rachat, cautions, comptes courants, capitaux propres négatifs.
  Rubrique « À creuser » : associé absent du dernier tableau, aller-retour de titres, prix qui ne dit pas tout
- ✅ Liens créés par ces faits (lecture sûre seulement) : associé, ancien associé, participation, mandat déclaré, société citée ;
  les sociétés découvertes entrent dans la cascade, et les actes des associés et filiales sont lus à leur tour (3 par défaut)
- 🟡 Recherche inverse « quels actes citent telle société ou personne » (page « Actes lus ») : index local des actes déjà lus, commun à
  toutes les investigations et conservé après leur suppression. Chaque investigation y recoupe son réseau. Ne couvre pas les actes
  du registre que la plateforme n'a pas lus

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
- ✅ Comptes protégés par mot de passe (administrateur créé par ADMIN_EMAIL / ADMIN_PASSWORD, gestion des comptes dans Paramètres) · ✅ file d'attente en base · ✅ migrations Alembic · ✅ CI GitHub Actions (tests backend sur SQLite et PostgreSQL, build frontend)


## Audit des comptes et actes déposés (INPI RNE)
- ✅ Comptes saisis (liasse) : charges exceptionnelles de gestion (dons, libéralités, pénalités), confidentialité (y compris rapport du CAC confidentiel), exercices de durée atypique, dépôts tardifs
- ✅ Texte des 2 derniers comptes publics (PDF, sans OCR) : rapport du CAC présent ou absent, réserves, refus de certifier, continuité d'exploitation, bloc de signature ou signature électronique, mentions de dons / mécénat / conventions réglementées / comptes courants d'associés
- ✅ CAC absent alors que 2 des 3 seuils légaux sont dépassés (5 M€ de bilan, 10 M€ de CA, 50 salariés ; 4 M€ et 8 M€ pour les exercices ouverts avant 2024)
- ✅ OCR des documents numérisés en entier, pages tournées redressées (processus séparé, plafonné en mémoire ; seule une page
  bloquée plus de 20 minutes est abandonnée et signalée)


## Pistes d'investigation (automatisées)
1. ✅ Jugements de procédure collective du réseau (nature, tribunal, mandataires) et reprises d'actifs (plan de cession, vente de fonds) par une société liée — ⏳ copie des jugements : greffe
2. ✅ Chronologie des nominations (BODACC + actes RNE), mandats courts, changements dans les 6 mois avant un jugement — ⏳ lecture des PV : manuelle
3. ✅ Dépôt des comptes par exercice : public, confidentiel, publié au BODACC ou aucune trace — ⏳ injonction de déposer : greffe
4. ✅ Parcours des dirigeants : mandats, sociétés cessées ou éphémères, procédures, sanctions personnelles publiées au BODACC (faillite personnelle, interdiction de gérer) — ⏳ fichier des interdits de gérer : non public
5. ✅ BFR et dettes fiscales et sociales depuis les comptes saisis INPI — ⏳ privilèges Trésor/URSSAF : greffe (payant)
6. ✅ Marchés publics (DECP, titulaire ou co-titulaire, cible et sociétés des dirigeants) — ✅ sanctions AMF et gels des avoirs criblés automatiquement · ⏳ ACPR


## Sanctions (criblage automatique)
- ✅ Liste complète des décisions de la Commission des sanctions de l'AMF et des transactions homologuées, croisée avec
  la cible, les sociétés liées et les dirigeants ; décision PDF en lien ; homonymie « faible » si la dénomination exacte
  est citée, « moyenne » pour un nom plus long (filiale) ou une personne (l'AMF ne publie pas la date de naissance)
- ✅ Registre national des gels des avoirs (DG Trésor, open data) : correspondance exacte du nom, puis contrôle du prénom
  et du mois de naissance ; une date divergente écarte l'homonyme
- ✅ Liste consolidée des sanctions financières de l'UE : dénomination exacte (hors forme juridique) pour les sociétés,
  nom + prénom sur chaque alias pour les personnes, date de naissance divergente = homonyme écarté, concordante = risque faible
- ✅ Onglet « Sanctions » : bilan source par source (interrogée, inaccessible, à consulter, non configurée), ce que chaque
  liste couvre et ne couvre pas, et l'avertissement « un résultat vide ne prouve pas l'absence de sanction » (repris dans le PDF)
- ✅ Site de l'AMF en panne : nouveaux essais espacés, puis dernière copie conservée en base (sa date est affichée) ;
  sans copie, la source est signalée « inaccessible » et l'investigation continue
- ✅ Red flags `SANCTION_AMF`, `GEL_AVOIRS` et `SANCTION_UE`, documents « sanction » dans la bibliothèque

## Comparaison de 2 à 5 investigations
- ✅ `GET /api/compare?ids=a,b,c` : dirigeants, sociétés, adresses et commissaires aux comptes communs, avec la place de chacun dans
  chaque réseau, tableau des points communs deux à deux et comptes côte à côte. La forme `?a=…&b=…` reste disponible
- ✅ Flux financiers entre les sociétés comparées : sous-traitances et groupements déclarés, cessions, loyers et conventions cités dans
  un acte lu. Acheteurs publics communs, sans les clients d'un commissaire aux comptes partagé
- ✅ Page « Comparer » : sociétés communes (SIREN), personnes communes (nom + prénom + mois de naissance),
  homonymes possibles (date manquante d'un côté), adresses de siège communes
- ✅ Pour chaque lien, chemin le plus court vers chacune des deux cibles (la « passerelle » entre les réseaux)
- ✅ Commissaires aux comptes communs signalés comme liens faibles


## Surveillance
- ✅ Entreprises suivies (page « Surveillance », bouton « Surveiller » sur une investigation)
- ✅ Alertes : changement de dirigeants (arrivées et départs), capital, siège, dénomination, comptes déposés, cessation, procédure collective, conciliation, radiation, nouvelle annonce BODACC
- ✅ Import d'une liste de SIREN, SIRET ou noms (200 lignes) : un nom ambigu est à choisir, rien n'est ajouté sans validation
- ✅ Nouvel acte ou nouveaux comptes à l'INPI, si le compte INPI est configuré. Une panne de l'INPI n'empêche pas le reste
- ✅ Vérification quotidienne par GitHub Actions (gratuit, compatible avec la mise en veille de Render) et à la demande, par lots
  qui reprennent après une coupure. L'API vérifie aussi d'elle-même les entreprises en retard de plus de 20 heures dès qu'elle est
  éveillée (`WATCH_AUTO=false` pour l'arrêter)
- 🟡 E-mails d'alerte : serveur SMTP à configurer (Brevo gratuit)


## Historique et journal des changements (décembre 2026)
- ✅ L'état de chaque société est conservé à chaque passage (fin d'investigation, sociétés liées comprises, et vérification de
  surveillance) : dénomination, forme juridique, activité, état administratif, siège, dirigeants, dernier capital publié au BODACC,
  procédures collectives, comptes déposés, radiations (tables `company_snapshots` et `company_changes`, indépendantes des investigations)
- ✅ Chaque passage est comparé au dernier état connu, quelle que soit son origine : une vérification de surveillance détecte aussi ce
  qui a changé depuis la dernière investigation, et inversement. Le premier passage sert de référence
- ✅ Changements détectés : arrivée et départ de dirigeants, augmentation ou réduction de capital, transfert du siège (SIRET) ou
  changement d'adresse, nouvelle procédure collective, nouveaux comptes déposés, radiation, cessation, dénomination, forme, activité
- ✅ Pas de faux changement : un champ inconnu (source indisponible) n'est jamais comparé ; procédures, comptes et radiations ne sont
  comparés qu'après une lecture complète du BODACC (la première vérification de surveillance lit tout l'historique)
- ✅ Alertes : chaque changement d'une société surveillée devient une alerte (et un e-mail pour la surveillance)
- ✅ Interface : onglet « Historique » d'une investigation (état connu, journal, changements des sociétés liées, passages) et page
  « Changements » (journal global filtrable par SIREN, type et gravité). API : `/api/changes`, `/api/companies/{siren}/history`,
  `/api/investigations/{id}/changes`


## Conflits d'intérêts et financements (décembre 2026)
- ✅ Élus : Répertoire national des élus (ministère de l'Intérieur, data.gouv.fr) chargé en base au démarrage puis chaque mois ;
  chaque personne de l'investigation est rapprochée sur nom + premier prénom + mois de naissance (même certitude que les mandats sociaux).
  Règles `ELU_DIRIGEANT` (information si seuls des organismes publics ou associatifs) et `ELU_MARCHES_PUBLICS` (marchés DECP/BOAMP
  attribués par un acheteur du territoire de l'élu)
- ✅ Représentants d'intérêts : répertoire de la HATVP (vues fusionnées ; copie data.gouv.fr si le site de la HATVP est indisponible) :
  sociétés inscrites et sociétés clientes déclarées (SIREN), dirigeants et collaborateurs (nom et prénom seulement : homonymie possible).
  Règles `REPRESENTANT_INTERETS` et `ELU_ET_LOBBYISTE_ASSOCIES` (un élu et un représentant d'intérêts dirigent la même société)
- ✅ Page Sources : état des deux référentiels et bouton « Recharger » ; rechargement quotidien si plus de 30 jours (GitHub Actions)
- ✅ Liasse INPI : subventions d'exploitation et d'investissement, emprunts et dettes financières divers (comptes courants d'associés),
  produits de participations, dividendes estimés (capitaux propres N-1 + résultat N − capitaux propres N). Piste « Argent public, dividendes
  et financements des associés » ; règles `SUBVENTIONS_ELEVEES`, `DISTRIBUTION_SUPERIEURE_RESULTAT`, `FINANCEMENT_ASSOCIES_ELEVE`
- ✅ `CONSEIL_UNIPERSONNEL` : SASU ou EURL de conseil (NAF 70.22Z, 70.21Z, 73.20Z, 74.90B) sans salarié, CA d'au moins 150 000 €,
  création moins de 6 mois avant ou après un scrutin signalée
- ✅ Fiche personne : CA, résultat, effectif et NAF de chaque société ; filtre « Sans activité apparente » (CA < 10 000 €, aucun salarié) ;
  encart « Fonctions publiques et influence »
- ⏳ Subventions nominatives des collectivités (SCDL), aides à la presse, propriétaires des médias, veille sectorielle des procédures collectives


## Commande publique (décembre 2026)
- ✅ DECP : jeu « decp-2022-marches-valides » (format 2024, mis à jour en continu) à partir du 1er janvier 2024 et jeu « decp-v3 »
  (arrêté en février 2024) avant cette date, sans double compte ; titulaire et co-titulaires (groupements) ; totaux, période,
  répartition par nature et par acheteur calculés par l'API même quand la liste des marchés est tronquée
- ✅ Société enquêtée et jusqu'à 15 sociétés du réseau (dirigées par un élu d'abord, puis sociétés des dirigeants, actives d'abord) ;
  organismes publics et associatifs du réseau écartés
- ✅ Acheteurs identifiés par l'Annuaire des entreprises (40 au plus, plus gros montants d'abord) : nom, commune, département, région,
  intercommunalité et, pour les collectivités, liste de leurs élus
- ✅ Règle `ELU_ACHETEUR_MARCHES` : un dirigeant de la société attributaire figure parmi les élus de la collectivité acheteuse
  (nom, prénoms, mois de naissance), sans dépendre du Répertoire national des élus
- ✅ Règle `ELU_MARCHES_PUBLICS` étendue à toutes les sociétés du réseau et fondée sur les codes officiels (commune, SIREN d'EPCI,
  département, région) : « collectivité de l'élu » (élevé) ou « acheteur situé sur son territoire » (moyen) ; rapprochement par nom
  conservé pour le BOAMP et les investigations antérieures
- ✅ Règle `LOBBY_MARCHES_PUBLICS` : société attributaire inscrite à la HATVP, cliente ou dirigée par un représentant d'intérêts
- ✅ Onglet « Marchés publics » (alertes, tableau par société, principaux acheteurs, marchés avec procédure et offre unique signalée),
  section du rapport PDF, piste « Sources complémentaires » ; API `GET /api/investigations/{id}/public-contracts`

## Contrôle de légalité (décembre 2026)
- ✅ Lancé automatiquement à la fin de chaque recherche, sur la société et tout son réseau : grille de 35 points (dirigeants, organes de
  contrôle, flux et abus de biens sociaux, comptes, banqueroute et travail dissimulé)
- ✅ Chaque point porte un état : signal, rien relevé, donnée manquante ou contrôle manuel, avec la limite du contrôle automatique
- ✅ Textes associés aux alertes : articles relus un par un dans la base LEGI (décembre 2026) et liés à Légifrance, avec ce qu'il
  reste à vérifier ; une alerte est un indice, jamais une infraction établie
- ✅ 15 règles : capitaux propres sous la moitié du capital, distribution avec des capitaux insuffisants, ouverture incohérente avec la
  clôture précédente, hausse des charges externes, compte courant débiteur, caution donnée, cumul de mandats en SA, actionnaire
  majoritaire absent de la direction, détention juste sous 25 %, lien entre CAC et dirigeant, société créée autour d'une procédure,
  chiffre d'affaires sans salarié, activité réglementée, fermeture avec capitaux négatifs, réduction puis augmentation de capital
- ✅ Comptes détaillés INPI lus aussi pour les sociétés liées les plus proches (`LINKED_ACCOUNTS_COMPANIES`, 8 par défaut)
- ✅ Onglet « Légalité », résumé dans la synthèse, section du rapport PDF ; API `GET` et `POST /api/investigations/{id}/legality`
  (le `POST` réapplique les règles aux données déjà collectées)
- ✅ Actes : durée des mandats (décision, statuts, ou six exercices pour le commissaire aux comptes), renouvellements, apports en nature
  chiffrés, intervention, dispense ou réserve du commissaire aux apports ; quatre règles (`MANDAT_EXPIRE`, `APPORT_SANS_COMMISSAIRE`,
  `APPORT_VALEUR_CONTESTEE`, `APPORT_NATURE_IMPORTANT`)
- ✅ Signaux inspirés d'affaires publiques et de la méthode manuelle : autres créances en hausse, dettes fiscales en hausse et trésorerie en
  baisse, siège et dirigeant modifiés avant une procédure, direction entièrement remplacée, fonds vendu à une société liée avant une
  procédure, profil de société éphémère, holding sans moyens, SCI à la même adresse, activité commerciale d'un commissaire aux comptes,
  association dont un dirigeant dirige une société ; clause des statuts limitant les pouvoirs du dirigeant (onglet Actes)
- ⏳ Suivi automatique des modifications de textes par l'API Légifrance (compte PISTE)

## Score en quatre dimensions, preuves et synthèse exécutive

- ✅ Sous-scores de 0 à 100 : pénal et fraude, gouvernance et mandats, santé financière et flux, conformité et sanctions. Le score global combine
  tous les signaux ; il n'est pas la somme des quatre.
- ✅ Indices concordants sur 24 mois : poids × 1,5 pour trois indices, × 1,2 pour deux indices datés (`scoring.CLUSTERS`).
- ✅ Décote d'un fait ancien et sans suite (× 0,75 après 3 ans, 0,5 après 5 ans, 0,3 après 10 ans), jamais pour une société fermée, une sanction ou
  une situation en cours. Une anomalie comptable n'est décotée que si des comptes plus récents sont connus.
- ✅ Jauge et trois facteurs principaux dans l'application et en page 1 du PDF.
- ✅ « Voir la preuve » sur chaque alerte (`GET /api/investigations/{id}/red-flags/{flag}/preuve`) : extrait, page, ligne de comptes ou annonce, adresse de la
  source, date de consultation et empreinte SHA-256. Les preuves figurent aussi dans le PDF.
- ✅ Synthèse structurée (`services/executive.py`) : faits, montages, qualifications possibles avec articles vérifiés, pistes manuelles. Un récit d'IA qui cite
  un article hors de la liste vérifiée est écarté.

## Onglet « Graphe »

`GET /investigations/{id}/graph/explore` (services/graph_view.py), en lecture seule et sans appel externe. L'onglet « Cartographie » est conservé.

- Nœuds : société, personne physique, acte INPI lu, adresse de siège commune, marché public (un nœud par acheteur, 30 au plus). Taille selon le score de risque ou le chiffre d'affaires.
- Liens : mandat, détention (avec la part), flux financier (marché, sous-traitance, prix d'une cession, loyer ou convention cités dans un acte lu), adresse, acte, homonyme potentiel, alerte.
- Rouge : alerte moyenne à critique. Orange : alerte faible. `MULTI_MANDATS` porte sur un nombre et ne colore donc que la personne.
- Filtres : profondeur 1 à 3, liens sains masqués, année, familles de liens, sous-réseau isolé autour d'un nœud.
- Au clic, le panneau latéral donne la source, la date de consultation, la page et l'extrait de l'acte, et la preuve de chaque alerte.
- Une date de lien non publiée est dite comme telle : le lien est seulement borné par la vie des sociétés.
- Les ponts avec d'autres dossiers montrent la cible de ces dossiers et le chemin qui y mène.

## Index global et règles inter-dossiers

- ✅ `index_nodes` et `index_links` : sociétés, personnes, adresses de siège, capital, bénéficiaires effectifs et commissaires aux comptes
  de tous les dossiers terminés, avec la source et la date de chaque lien. Les associés lus dans les actes (`act_citations`) s'y ajoutent.
- ✅ Identité entre dossiers : SIREN, ou nom et mois de naissance. Une personne sans mois de naissance n'est jamais rapprochée.
- ✅ 8 règles (`services/cross_rules.py`) : `PONT_ENTRE_DOSSIERS`, `SCI_LIEE_AUTRE_DOSSIER`, `PARTICIPATIONS_CIRCULAIRES`, `CARROUSEL_DIRIGEANT`,
  `CARROUSEL_DOMICILIATION`, `ELU_LIE_ATTRIBUTAIRE`, `PERSONNE_ACTES_HORS_REGISTRE`, `CAC_INTERETS_COMMUNS`.
- ✅ Un nouveau dossier met à jour les cinq dossiers terminés les plus proches ; supprimer un dossier l'efface de l'index.
- ✅ Sous-traitance déclarée dans les DECP depuis 2024 (sous-traitant ou donneur d'ordre).
- Limites : les loyers et factures ne sont pas publics ; l'expert-comptable ne figure dans aucun registre ouvert.
