# planning-relay

Recopie toutes les heures un planning de travail (Silae RH Suite) dans le Google Agenda lu par l'affichage familial. Envoie un mail récapitulatif à chaque changement.

Un passage : lire la ligne de la personne suivie (les collègues sont écartés dès la lecture), comparer avec l'agenda, qui sert d'état de référence, envoyer un mail s'il y a des écarts, puis écrire dans l'agenda. Seuls les événements portant la propriété privée `planning_relay` sont touchés.

## Branches

Deux environnements : `dev` (la construction) et `main` (la prod), toutes deux protégées : passage par une pull request et CI verte obligatoires. La fusion dans `dev` construit les images (tag `dev`) ; la pull request `dev` → `main` les promeut en prod (tags `prod` et `latest`), sans reconstruire. Cette dernière se fusionne avec un **commit de merge**, jamais en squash ni en rebase, pour que `dev` et `main` ne divergent pas.

## Exécution sur rp-meliodas

Comme les autres services du Pi : un dossier `~/planning-relay` avec `docker-compose.prod.yml` et un `.env` en `600`. Le conteneur `planning-relay` tourne en permanence et fait un passage à chaque heure pile (hh:00, heure de Paris), jamais au démarrage. Watchtower le met à jour à chaque nouvelle image `latest`, et metryx l'affiche avec son état de santé. Les fichiers sont dans [deploy/](deploy/).

```sh
# sur le Pi
mkdir -p ~/planning-relay && cd ~/planning-relay
# copier deploy/docker-compose.prod.yml et deploy/.env.example (→ .env, à remplir)
chmod 600 .env
docker compose -f docker-compose.prod.yml up -d
docker logs -f planning-relay          # journal des passages
docker exec planning-relay planning-relay sync   # passage immédiat, si besoin
```

Le conteneur passe en `unhealthy` après 3 échecs d'affilée, ou si aucun passage n'a eu lieu depuis 2 h 30. Au 3e échec, un mail d'alerte part, une seule fois par série. L'état vit dans le volume `planning-relay-data`.

| Variable | Rôle |
|---|---|
| `PLATFORM_USER`, `PLATFORM_PASSWORD` | Connexion à sirh.software |
| `PERSON_MATCH` | Matricule Silae de la personne suivie (champ `employee`) |
| `GOOGLE_SA_JSON` | Clé du compte de service (scope `calendar.events`) |
| `CALENDAR_ID` | Agenda de l'affichage |
| `SMTP_USER`, `SMTP_PASSWORD` | Expéditeur Gmail et mot de passe d'application |
| `MAIL_TO` | Destinataires, séparés par des virgules |
| `SKIP_CODES` | Codes à ne pas reporter (défaut `R,RF` : un jour vide est un repos) |
| `EVENT_COLOR_ID` | Couleur Google Agenda (1 à 11) |
| `SILAE_ACTIF` | `0` : le conteneur ne lit plus Silae (plus de planning à suivre) et ne fait que le passage horaires ; défaut `1` |
| `DRY_RUN` | `1` : ne rien écrire ni envoyer |
| `KIDSYNC_URL`, `KIDSYNC_TOKEN` | Adresse du serveur de kidsync et son jeton : le conteneur `horaires` y va chercher les inscriptions des enfants à chaque passage |
| `KIDSYNC_ENFANTS` | Les enfants suivis (défaut `lyam,noah`), même absents du fichier : leurs anciennes cartes sont retirées de l'agenda |
| `KIDSYNC_FILE` | À la place de l'URL, un fichier local `inscriptions.json` |
| `VACANCES_FILE` | Force un fichier `vacances.json` précis ; sinon `/data/vacances.json` puis celui de l'image |
| `EXCEPTIONS_FILE` | Force un fichier `exceptions.json` précis ; sinon `/data/exceptions.json` puis celui de l'image |

## Horaires en dur

Le conteneur `planning-relay-horaires` (même image, `CONNECTOR=horaires`) publie les postes de Rudy, Léa, Luis et Caroline, qui ne sont pas dans Silae, et la poubelle du jeudi (« Poubelle — Jaune » / « Poubelle — Noire », le jeudi à 20h pour 30 min, avec des rappels 1 h et 30 min avant, catégorie `poubelle`). Ils sont écrits dans [src/planning_relay/donnees/horaires.json](src/planning_relay/donnees/horaires.json), au format repris d'AbView : `fixed` (mêmes horaires chaque semaine), `shift` (rotation sur plusieurs semaines, avec `cycleAnchor` ou `offset`, `weekOverrides` et `exceptions`) ou `allday` (certains jours, sur la journée entière ou à `hours` si donné, `alternating` par parité de semaine, catégorie donnée par `categorie`).

**Tableau de bord.** Pour changer des horaires ou le jour de la poubelle sans passer par le code (ni PR, ni promotion), le service `tableau` (`planning-relay tableau`, même image, même volume) sert une petite page web. Il écrit `/data/horaires.json`, que chaque passage préfère au fichier de l'image ; la modification est prise en compte à l'heure pile suivante. Chaque enregistrement garde l'ancienne version (30 dernières, restaurables), et « Revenir aux horaires de l'image » supprime la version modifiée. Un éditeur commun couvre tous les cas : des lignes « jours cochés + début + fin » pour les horaires fixes (Rudy, Léa : une ligne de plus si un jour a d'autres heures), un cycle de semaines avec poste et heures par jour pour les postes (Luis, Caroline, avec « cette semaine est la semaine n° X du cycle »), un jour, une heure et les couleurs pour la poubelle, des rappels pour chaque personne, et l'ajout ou la suppression d'une personne. Seules les semaines particulières (`weekOverrides`) et la couleur restent dans la zone « JSON brut ». Une section « AbView » règle le nom affiché dans l'en-tête d'AbView : elle écrit `/data/abview.json` (`{"name": "…"}`), que le frontend d'AbView lira depuis le même volume. Le contenu des horaires est validé avec les mêmes calculs que les passages avant d'être écrit.

**Vacances.** `horaires.json` dit le quotidien ; `vacances.json` dit les exceptions datées, pour tout le monde, une entrée par période avec la personne concernée : `[{"name": "Rudy", "from": "2026-12-21", "to": "2026-12-27", "label": "Vacances de Noël"}]`. Dates complètes avec l'année, bornes incluses : aucun impact sur les autres années ni les autres personnes. Un jour de vacances ne produit aucun poste, et l'événement déjà dans l'agenda pour ce jour est supprimé au passage suivant. Même préférence que les horaires : `/data/vacances.json` (volume, éditable sans rebuild) est préféré au fichier de l'image `src/planning_relay/donnees/vacances.json` ; `VACANCES_FILE` force un fichier précis. Fichier absent : aucune vacances. Fichier mal formé : passage en échec sans rien écrire, plutôt que recréer des horaires pendant des vacances. Les périodes terminées depuis plus de 30 jours sont purgées du fichier du volume. La gestion des vacances dans le tableau de bord viendra dans un deuxième temps ; en attendant, éditer le JSON du volume ou celui du dépôt.

**Exceptions d'horaire.** `exceptions.json` décale les heures d'**un jour** pour une personne, une entrée par personne et par jour : `[{"name": "Caroline", "date": "2026-12-21", "hours": "12:15-20:15", "label": "Décalé"}]`. Le poste (Soir, Nuit…) reste celui du planning, seules les heures changent ; la clé facultative `shift` le remplace aussi (`{"name": "Caroline", "date": "2026-12-22", "hours": "05:00-13:00", "shift": "Matin"}`), y compris un jour de repos. Sans `shift`, un jour de repos, l'exception crée un créneau « Travail ». `date` est le jour de **début** : « 21:00-05:00 » le 21 est la nuit du 21 au 22. Début et fin identiques sont refusés, comme deux exceptions le même jour. Les vacances restent prioritaires. Même fonctionnement que `vacances.json` : le fichier du volume est préféré, un fichier mal formé fait échouer le passage sans rien écrire, les exceptions passées depuis plus de 30 jours sont purgées. `label` n'est qu'un commentaire, il n'apparaît pas dans l'agenda. L'agenda est la copie exacte des fichiers : une correction faite à la main dans Google Agenda doit aussi être écrite ici, sinon elle est réécrite au passage suivant.

Accès : le port n'est publié que sur `127.0.0.1:8088` du Pi, et on l'ouvre par Tailscale avec `sudo tailscale serve --bg 8088` (HTTPS, uniquement depuis le tailnet). `TABLEAU_MDP` dans le `.env` ajoute un mot de passe (HTTP Basic, freiné à 1 essai par seconde) ; chaque formulaire porte un jeton anti-CSRF. Ne pas l'exposer à Internet.

L'agenda est la copie exacte du fichier : un poste modifié est réécrit sans « (modifié) », un poste retiré est supprimé, et **aucun mail n'est envoyé** (les mails restent réservés au planning Silae). Chaque personne a sa propre clé (`planning_relay=horaires-<prénom>`), le titre est « Prénom — Poste » pour une rotation et le prénom seul pour des horaires fixes, la catégorie `travail` est posée comme pour Silae, et les postes sont en Paon (`EVENT_COLOR_ID=7`, la couleur du travail dans AbView ; la poubelle n'a pas de couleur, champ `couleur` vide). Aucun poste n'a de notification ; la poubelle en a deux (`rappels` : 60 et 30 minutes avant le début, soit 19h et 19h30 pour un événement à 20h). Le conteneur regarde 2 semaines (`WEEKS=2` : semaine en cours et suivante, soit 7 à 13 jours d'avance, assez pour les 8 jours affichés par AbView) ; les jours passés ne sont jamais touchés. Changer un horaire : modifier le fichier, PR, merge ; Watchtower déploie et le passage suivant met l'agenda à jour.

```sh
docker exec planning-relay-horaires planning-relay sync   # passage immédiat
```

## Développement

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
```

`CONNECTOR=fichier PLANNING_FILE=exemples/planning.json DRY_RUN=1` fait tourner un passage sans la plateforme.

### Inscriptions des enfants (kidsync)

kidsync (dépôt `Rxdy/kidsync`) relève le planning du portail MJC et le sert en lecture seule (`inscriptions.json` : une entrée par date, enfant et activité, statut `prevu`, `reserve`, `ecart` ou `a_inscrire`). **Le conteneur des horaires** (`CONNECTOR=horaires`) y va chercher les inscriptions dans le même passage que les horaires dès que `KIDSYNC_URL` est défini : pas de conteneur à part, un seul compteur de santé.

- Il recopie **uniquement les inscriptions `reserve`**, comme `horaires` : une clé par groupe d'enfants (`planning_relay=kidsync-lyam-noah`), aucun mail, agenda identique à la source (une inscription qui repasse en écart est retirée).
- **Une carte commune** pour les enfants inscrits pareil le même jour : titre « Lyam et Noah », comme la carte « Garde » ; le libellé « Périscolaire » vient de la catégorie (AbView l'affiche au-dessus). Mercredis MJC de 7h30 à 19h, soirs de 16h30 à 19h. Si un seul enfant est inscrit, ou si leurs horaires diffèrent, chacun a sa carte (« Lyam »). Clés : `kidsync-lyam-noah`, `kidsync-lyam`, `kidsync-noah`. Fenêtre : celle du conteneur (`WEEKS`, deux semaines pour les horaires).
- Catégorie `periscolaire` (mercredis MJC compris), sans couleur Google ni notification. AbView doit la connaître pour la colorer.
- **Cantine** (portail école, « Pause méridienne », 11h30–13h30) : une carte à part « Lyam et Noah » avec sa propre catégorie `cantine` et ses clés (`kidsync-cantine-lyam-noah`…), séparée du périscolaire d'un même jour. Seules les cantines réservées sont publiées.
- Variables : `KIDSYNC_URL` (adresse du serveur de kidsync) et `KIDSYNC_TOKEN` (son jeton), à mettre dans le `.env` du Pi. `KIDSYNC_FILE` lit un fichier local à la place.
- Si le serveur de kidsync est injoignable (le poste est éteint), le passage ne change rien aux inscriptions et n'est pas compté comme un échec : les horaires sont publiés comme d'habitude. Un jeton refusé, lui, est un échec.
- `CONNECTOR=kidsync` existe aussi pour un conteneur qui ne ferait que les inscriptions ; ce n'est pas nécessaire.
- Essai sans rien écrire : `CONNECTOR=horaires KIDSYNC_FILE=…/inscriptions.json DRY_RUN=1`.

## Publier une version

```
make release V=1.4.0
```

Les images se construisent à la fusion dans `dev`, une seule fois, et seulement pour les services dont les sources ont changé. Fusionner `dev` dans `main` reprend les mêmes images sans les reconstruire : elles reçoivent les tags `prod` et `latest`, et Watchtower installe `latest` sur le Pi. `make release V=1.4.0` (ou `scripts/release.sh 1.4.0`), lancé depuis `main` à jour et propre, pose le tag `v1.4.0`. La CI ajoute ce tag aux images de la prod et crée la Release GitHub avec le manifeste, qui donne l'image exacte de chaque service. Pour figer une version sur le Pi, mettre l'image en `:v1.4.0` au lieu de `:latest` dans son compose. Les images jamais promues sont supprimées au bout de 14 jours.
