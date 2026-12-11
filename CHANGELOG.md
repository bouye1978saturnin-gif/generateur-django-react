# Changelog

Historique du générateur, fondé uniquement sur les tags et commits présents dans le dépôt Git.
Une version n'est **publiée** que lorsqu'un tag Git annoté la désigne : `copier copy` et
`copier update` utilisent le dernier tag. Tout le reste figure sous « Non publié ».

Format : versions publiées (tags), puis changements non publiés ; pour chacune, améliorations,
corrections, changements nécessitant une intervention manuelle et limitations connues.

---

## Non publié

Changements présents sur la branche principale après le dernier tag, **disponibles pour les projets
seulement à partir de la prochaine version taguée**.

### Documentation

- Maintenance documentaire après la publication de `v0.6.2` (`README.md` racine, `CHANGELOG.md`) : empreinte du
  commit de `v0.6.2`, liste complète des fichiers modifiés par `v0.6.2`, formulations conditionnelles devenues
  inutiles, commande de mise à jour vers une version précise (`--vcs-ref`). Aucun changement du modèle : les
  projets générés ne sont pas concernés.

### Améliorations

- Tests du générateur : mise à jour depuis la version publiée **0.6.2** (`tests/test_version_upgrade.py` :
  `RELEASES`, `CLONE_EOL` = `lf`, situations A, B et C, SQLite et PostgreSQL ; variantes « autre poste » et
  PostgreSQL réel en suite complète). Pas de situation D depuis 0.6.2 (modèle identique à la version courante).
  Suite rapide : 32 scénarios de mise à jour au lieu de 26.

---

## [0.6.2] — 2026-12-10

Tag `v0.6.2` (commit `8ec3af1`) : « Version 0.6.2 : corrections de sécurité ».

### Notes de version

- **Version corrective de sécurité** de `v0.6.1` : dépendances corrigées (Django, React Router,
  follow-redirects), déconnexion qui ne laisse aucun jeton dans le navigateur, session stockée en un seul
  enregistrement et liée à chaque onglet (aucune requête envoyée ni rejouée sous un autre compte que celui
  affiché), profil enregistré champ par champ, bouton désactivé pendant le chargement. Aucune migration et aucune
  variable d'environnement nouvelles ; les utilisateurs se reconnectent une fois après la mise à jour.
- **Projets `v0.6.1`** : mise à jour couverte par les tests du générateur (SQLite et PostgreSQL, situations A, B
  et C). Après la mise à jour,
  réinstaller les dépendances (voir les interventions manuelles). Copier **9.19.1** minimum.

### Corrections (sécurité)

- **Django 5.2.18 → 5.2.19** (LTS, version de sécurité du 3 novembre 2026). Elle corrige notamment
  CVE-2026-108147 (consommation mémoire de `MultiPartParser` par un envoi de fichier encodé en base64 ;
  l'analyseur multipart est actif dans DRF) ; les autres failles corrigées (GeoDjango, `cache_page`) ne
  concernent pas le code généré.
- **React Router 7.18.4 → 7.18.5** (`react-router-dom` et `react-router`) : GHSA-2rq8-3rm6-2w8f
  (CVE-2026-139995) et GHSA-qhgm-jj2j-75wj (CVE-2026-139996). Non exploitables dans l'application générée
  (routage déclaratif, sans rendu serveur ni turbo-stream), mais signalées « high » par `npm audit`.
- **follow-redirects 1.16.1 → 1.16.3** (dépendance d'`axios`, plage inchangée) : GHSA-mrwp-f3q8-3g9p
  (CVE-2026-116689). Non utilisé par `axios` dans le navigateur, mais signalé « high » par `npm audit`.
  Verrou npm : seules ces trois entrées et la plage de `react-router-dom` changent ; `npm audit` : 0 vulnérabilité.
- **Déconnexion incomplète** : les tokens n'étaient effacés du navigateur qu'**après** la réponse du serveur ;
  un rechargement ou une fermeture de l'onglet pendant la déconnexion laissait une session valide (refresh
  token jusqu'à 7 jours) dans `localStorage`, accessible à la personne suivante sur un poste partagé. Les
  tokens sont désormais effacés avant l'appel réseau, puis le refresh token capturé est révoqué
  (`authApi.revokeSession`, renouvelé puis révoqué si l'access token a expiré). L'access token, non révocable,
  reste valide jusqu'à son expiration (15 min au plus).
- **Session ressuscitée après une déconnexion** : une réponse de renouvellement arrivée après une déconnexion
  ou une connexion faite dans un autre onglet réécrivait les tokens (session valide recréée, ou tokens d'un autre
  compte écrasés) ; un renouvellement refusé effaçait aussi la nouvelle session. La réponse n'est désormais
  écrite que si la session stockée est toujours celle renouvelée (même identifiant, même refresh token) ; sinon
  elle est ignorée (requête rejetée par `CanceledError`, sans redirection) et le refresh token qu'elle contient
  est révoqué. Connexion, renouvellement et déconnexion s'exécutent sous un verrou commun aux onglets (Web Locks)
  quand le navigateur le fournit ; la déconnexion révoque sous ce verrou, si bien qu'un renouvellement en attente
  dans un autre onglet n'obtient plus de nouveaux tokens d'une session en cours de révocation. Une session
  terminée (déconnexion ou remplacement) qu'une écriture tardive d'un autre onglet rétablirait n'est jamais
  adoptée : elle est retirée et révoquée (liste des sessions terminées, `auth_ended_sessions`).
- **Requêtes envoyées sous un autre compte (plusieurs onglets)** : les tokens étant partagés par tous les
  onglets, un onglet resté ouvert après une connexion à un autre compte dans un autre onglet affichait l'ancien
  compte mais envoyait ses requêtes — enregistrements compris — avec les tokens du nouveau ; une requête lancée
  sous l'ancien compte et refusée (access expiré) était rejouée sous le nouveau après renouvellement, y compris
  après une reconnexion dans le même onglet. La session est désormais stockée dans **un seul enregistrement**
  `localStorage` (`auth_session` : identifiant aléatoire créé à chaque connexion, access token, refresh token),
  toujours lu et écrit d'un bloc, et chaque onglet retient l'identifiant de sa session
  (`src/api/sessionIdentity.js`, nouveau). Une requête n'est envoyée, rejouée ni transmise à la page qu'avec les
  tokens d'un enregistrement portant cet identifiant : jamais avec ceux d'un autre compte que celui affiché, y
  compris lorsque la copie du stockage propre à l'onglet est en retard (les navigateurs ne propagent les
  écritures entre onglets qu'avec un délai qu'ils ne garantissent pas ; deux clés séparées pouvaient alors
  associer l'identifiant d'une session aux tokens d'une autre). Sinon, elle est annulée (`CanceledError`) et
  l'onglet est rechargé (`AuthContext`, événement `storage`). Un renouvellement ordinaire des tokens ne recharge
  rien. Aucun accès sans identifiants ni élévation de privilèges : le serveur appliquait les droits du compte
  effectivement connecté dans le navigateur.
- **Profil (`PATCH /api/v1/auth/me/`)** : `UserProfileSerializer` enregistrait tout l'utilisateur chargé au
  début de la requête ; une désactivation du compte, un changement de mot de passe ou un retrait de droits
  (`is_staff`, `is_superuser`) effectué pendant la requête était annulé. Seuls les champs de profil validés
  (`username`, `first_name`, `last_name`) sont désormais écrits (`save(update_fields=…)`) ; corps vide : aucune
  écriture. Les champs protégés envoyés dans le corps restaient déjà ignorés (aucune élévation de privilèges).
- **Bouton** : un `disabled={false}` explicite réactivait un bouton en cours de chargement (double soumission
  possible). L'état est calculé par `components/ui/buttonState.js` et appliqué après les propriétés transmises ;
  `aria-busy` pendant le chargement, icône de chargement masquée aux lecteurs d'écran.

### Améliorations

- Tests du projet généré : 7 tests backend (`ProfileUpdateDoesNotOverwriteAccountStateTests` : désactivation,
  mot de passe et droits modifiés pendant la requête, champs protégés, champs écrits, corps vide), 22 tests
  `node --test` de session dans `client.test.js` (5 pour la déconnexion et le renouvellement, 10 pour l'identité
  de session, 7 pour l'enregistrement unique, l'ancien stockage et les sessions rétablies), 24 tests dans
  `multiTab.test.js` (12 scénarios à plusieurs onglets, joués avec et sans Web Locks, sur un modèle de navigateur
  où chaque onglet a sa propre copie du stockage et reçoit les écritures des autres avec un retard choisi par le
  test, sans hypothèse de durée ; `multiTabHarness.js`) et 7 tests du bouton (`buttonState.test.js`). Les défauts
  corrigés ont été reproduits avant correction ; les tests de session échouent avec le code de `v0.6.1`. Ces
  scénarios sont simulés : ils ne remplacent pas une vérification dans de vrais navigateurs.
- Tests du générateur : mise à jour depuis la version publiée **0.6.1** (`tests/test_version_upgrade.py` :
  `RELEASES`, `CLONE_EOL` = `lf`, situations A, B et C, SQLite et PostgreSQL ; variantes « autre poste » et
  PostgreSQL réel en suite complète) ; nouveautés de la version vérifiées après chaque mise à jour.

### Changements nécessitant une intervention manuelle

- Après `copier update` : réinstaller les dépendances (`pip install -r backend/requirements.txt`, puis
  `npm ci` dans `frontend/`) et relancer les tests.
- Fichiers modifiés par cette version, à fusionner s'ils ont été personnalisés : `backend/accounts/serializers.py`,
  `backend/accounts/tests.py`, `frontend/src/api/client.js`, `frontend/src/api/client.test.js`,
  `frontend/src/api/auth.js`, `frontend/src/features/auth/session.js`,
  `frontend/src/features/auth/AuthContext.jsx`, `frontend/src/components/ui/Button.jsx`, `frontend/package.json`,
  `frontend/package-lock.json`, ainsi que `backend/requirements.txt` et `README.md` (ces deux derniers ajoutés à
  la liste après la publication : ils étaient bien modifiés par `v0.6.2`). En cas de conflit sur le verrou npm, garder la version du modèle puis relancer
  `npm install` pour les dépendances ajoutées par le projet.
- Code qui appelait `endSession()` en supposant les tokens encore présents pendant l'appel : ils sont désormais
  effacés dès le début de la déconnexion.
- Fichiers ajoutés : `frontend/src/api/sessionIdentity.js`, `frontend/src/api/multiTab.test.js`,
  `frontend/src/api/multiTabHarness.js` (banc d'essai des tests, jamais importé par l'application),
  `frontend/src/components/ui/buttonState.js` et `buttonState.test.js`.
- **Reconnexion unique** : les sessions ouvertes avant la mise à jour (tokens dans les clés `access_token` et
  `refresh_token`) ne sont pas reprises, car rien ne garantit que ces deux clés appartiennent au même compte ;
  elles sont retirées au premier chargement de la page et leur refresh token est révoqué (au mieux). Chaque
  utilisateur se reconnecte une fois.
- Code qui lisait ou écrivait les tokens dans `localStorage` : lire la session par `readSession()`
  (`src/api/sessionIdentity.js`) et ouvrir une session personnalisée par `beginSession({ access, refresh })`
  (`src/features/auth/session.js`), jamais par écriture directe. Requêtes hors de `src/api/client.js` (autre
  instance d'axios, `fetch`) : non protégées. Une requête annulée après un changement de session rejette une
  `CanceledError` (`axios.isCancel(error)`) juste avant le rechargement de l'onglet. `endSession()` est
  désormais attendue sous le verrou commun aux onglets.

### Limitations connues

- **Sécurité** : tokens dans `localStorage` (exposés en cas de faille XSS) ; access token valide jusqu'à 15 min
  après la déconnexion (seuls les refresh tokens sont révoqués) ; admin Django : changement de mot de passe et
  enregistrement d'un utilisateur par `save()` complet (comportement standard de Django).
- **Révocation « au mieux »** : restent valides côté serveur jusqu'à leur expiration (7 jours), sans être
  conservés par le navigateur, un refresh token dont la révocation échoue (serveur injoignable pendant la
  déconnexion, ou après un renouvellement devenu inutile), celui d'une session remplacée par une nouvelle
  connexion sans déconnexion préalable, celui d'une session perdue par écrasement (ci-dessous) et celui qu'un autre
  onglet a renouvelé juste avant une déconnexion faite dans un onglet dont la copie du stockage était en retard.
- **Plusieurs onglets** : un changement de session recharge les autres onglets (saisies non enregistrées
  perdues). Un onglet qui n'a pas encore reçu le changement agit encore sous le compte qu'il affiche (délai de
  propagation non garanti par les navigateurs).
- **Écrasement d'une session** : `localStorage` n'offre aucune écriture atomique entre onglets et le verrou Web
  Locks ne garantit pas que la copie du stockage d'un onglet soit à jour. Plus rarement avec ce verrou, une
  connexion ou une déconnexion peut être écrasée par le renouvellement d'une session plus ancienne dans un autre
  onglet, deux connexions simultanées n'en conservent qu'une, et deux renouvellements simultanés de la même
  session peuvent aboutir à une déconnexion. Effet : perte de session (reconnexion) ou rechargement sous la
  session restée stockée, qui est alors celle affichée ; jamais une requête sous un autre compte que celui
  affiché. Une session terminée rétablie ainsi est retirée et révoquée par l'onglet qui la voit ou au chargement
  suivant ; la liste des sessions terminées est tenue au mieux. Sans Web Locks (navigateur ancien, page servie en
  `http://` ailleurs que sur `localhost`), ces cas sont plus fréquents. Comportement vérifié par simulation ; la
  vérification dans de vrais navigateurs (Chrome, Firefox) reste manuelle.
- Le déploiement réel sur une plateforme cloud reste à valider (testé localement).

---

## [0.6.1] — 2026-11-30

Tag `v0.6.1` (commit de publication) : « Version 0.6.1 : corrections issues de la validation publique ». Le tag
annoté désigne le commit validé qui contient cette section ; son empreinte ne peut pas figurer dans ce commit.

### Notes de version

- **Version corrective** de `v0.6.0`, issue de sa validation publique (génération depuis l'URL Git, mises à
  jour depuis `v0.5.0`).
- Projet généré : messages d'erreur de connexion (Simple JWT) en français, barre de navigation responsive avec
  menu mobile accessible, carte « Mon profil » lisible sur petit écran, documentation Windows complétée.
  Aucune migration, aucune dépendance et aucune variable d'environnement nouvelles.
- **Projets `v0.6.0`** : mise à jour vérifiée (SQLite et PostgreSQL, avec et sans personnalisations) ; un
  `settings.py`, un `Navbar.jsx` ou un `DashboardPage.jsx` personnalisé peut entrer en conflit (voir les
  interventions manuelles ci-dessous). Copier **9.19.1** minimum, comme pour `v0.6.0`.

### Améliorations

- Barre de navigation responsive : navigation horizontale à partir de 640 px, menu repliable en dessous
  (bouton accessible `aria-expanded` / `aria-controls`, fermeture après navigation, après déconnexion et par
  la touche Échap, focus rendu au bouton). Liens définis une seule fois dans
  `frontend/src/components/ui/navigation.js`, testé par `node --test` (aucune nouvelle dépendance).
- Documentation Windows du projet généré et du générateur : activation de l'environnement virtuel
  facultative (appel direct de `.venv\Scripts\python.exe` quand la politique PowerShell refuse `activate`,
  sans modifier cette politique) ; identité Git configurée dans le projet seulement (`git config user.name`,
  `git config user.email`, adresse noreply GitHub) ; chemins courts et reprise après l'erreur pip des
  chemins longs ; ordre de tri différent entre SQLite et PostgreSQL ; conversion des chemins `/tmp` par
  Git Bash dans les commandes Docker.
- Tableau de bord : une adresse e-mail (ou un nom) longue sans espace passe à la ligne au lieu de sortir de
  la carte « Mon profil » sur petit écran (320 px) ; l'adresse reste entièrement lisible (classes Tailwind
  `min-w-0`, `shrink-0`, `wrap-anywhere`). Garde-fou statique `DashboardPage.layout.test.js` (`node --test`).
- Tests du générateur (`tests/test_update_code_merge.py`, simulation locale avec versions synthétiques) :
  fusion de `settings.py`, `urls.py` et `Navbar.jsx` personnalisés, conflit dans `INSTALLED_APPS` détecté
  (marqueurs, index Git, `git diff --check`, `check_update.py` code 2), résolution manuelle adaptée à ce cas
  (garder les deux applications), données métier, paramètres structurants et `backend/.env` conservés,
  idempotence. Projets SQLite et PostgreSQL (base réelle dans la suite complète, avec Docker).
- Tests de mise à jour depuis la version publiée 0.6.0 (`tests/test_version_upgrade.py`, simulation locale :
  tag réel aux empreintes vérifiées vers l'état courant) : situations A, B, C (SQLite et PostgreSQL), traduction
  JWT et nouvelle navigation présentes, idempotence ; situation D, lien ajouté dans `Navbar.jsx` : conflit
  détecté puis résolu en reportant le lien dans `navigation.js`.

### Corrections

- Messages d'erreur de Simple JWT affichés en anglais (« No active account found with the given
  credentials ») malgré `LANGUAGE_CODE = "fr-fr"` : `rest_framework_simplejwt` n'était pas déclaré dans
  `INSTALLED_APPS` (seule `rest_framework_simplejwt.token_blacklist` l'était), si bien que Django ne chargeait
  pas ses traductions. L'application est ajoutée (aucune table, aucune migration) ; test backend du 401 et
  du message français.
- Avertissement de Copier 9.19.1 « Make sure Git >= 2.24 is installed to improve updates. » documenté : il
  provient du refus, par les versions récentes de Git (vérifié avec 2.56.1), de `--inter-hunk-context=-1` ;
  Copier recommence alors avec `0`. Comportement de Copier, non corrigé par le générateur.
- Tests du générateur : correction de la dépendance des tests `init_env` à l'encodage de la console Windows.
  Ils échouaient lancés depuis une console sans `PYTHONIOENCODING` (sortie du script en cp1252, lue en UTF-8) ;
  les tests imposent désormais `PYTHONIOENCODING=utf-8` à ce sous-processus. Aucun changement du code généré.
- Tests du générateur (robustesse de la suite, aucune nouvelle fonctionnalité) : la même dépendance existait pour
  les autres sous-processus Python lancés par les tests (Copier, `check_update.py`, `init_env.py`, `manage.py`) ;
  elle faisait échouer 43 tests du diagnostic, de la synchronisation `.env` et du verrou structurel hors d'une
  console déjà en UTF-8. Les environnements communs des tests imposent désormais `PYTHONIOENCODING=utf-8`
  (une valeur explicite, comme celle du test de console ASCII, reste prioritaire) et les sorties de ces
  sous-processus sont décodées en UTF-8. Aucun changement du code généré.
- Tests du générateur (suite complète, `tests/test_version_upgrade.py`) : la variante « autre poste » des
  mises à jour (clone sous `core.autocrlf=true`) supposait une copie de travail en CRLF pour toute version
  source, ce qui faisait échouer les quatre scénarios depuis `v0.6.0` (SQLite et PostgreSQL, situations A et C).
  Les fins de ligne attendues sont désormais déclarées explicitement pour chaque version source (`CLONE_EOL`,
  sans valeur par défaut : une version non déclarée fait échouer le test) : `v0.4.0` et `v0.5.0`, sans
  `.gitattributes`, restent vérifiées en CRLF avec leurs modifications apparentes documentées ; `v0.6.0` est
  vérifiée en LF, imposé par le `.gitattributes` du modèle (`* text=auto eol=lf`), sans aucune modification
  apparente due aux fins de ligne, avec une copie de travail finale en LF. Tous les scénarios de mise à jour
  SQLite et PostgreSQL sont conservés (index et commit limités aux vrais changements). Aucun changement du
  code généré.

### Changements nécessitant une intervention manuelle

- Mise à jour d'un projet existant : `settings.py` (ajout d'une ligne dans `INSTALLED_APPS`), `Navbar.jsx`
  (réécrit) et `DashboardPage.jsx` (classes de mise en page) peuvent entrer en conflit avec des
  personnalisations de ces fichiers. Résolutions vérifiées par les tests, à adapter à chaque cas (pas de
  règle universelle) : dans `INSTALLED_APPS`, garder les deux côtés (l'application du projet et
  `rest_framework_simplejwt`) ; dans `Navbar.jsx`, reprendre la nouvelle version et déplacer les liens ajoutés
  dans `navigationLinks` (fichier `navigation.js`). Puis lancer `python scripts/check_update.py`.
- Aucune migration, aucune variable d'environnement et aucune dépendance nouvelles.

### Limitations connues

- Les interactions du menu (clics, touche Échap) sont testées sur la logique (`navigation.js`) et dans un
  navigateur réel pendant la validation, pas par un test automatisé de rendu React (aucune bibliothèque de
  rendu ajoutée).
- Mises à jour depuis la version 0.6.0 testées localement seulement (clone du dépôt, tag réel, état courant
  sous un tag fictif) ; la mise à jour depuis l'URL GitHub publiée reste à valider après publication.
- PostgreSQL : fusion et conflit sur base réelle exécutés seulement dans la suite complète (Docker).

---

## [0.6.0] — 2026-11-26

Tag `v0.6.0` (commit de publication) : « Version 0.6.0 : mises à jour Copier sécurisées ». Le tag annoté
désigne le commit validé qui contient cette section ; son empreinte ne peut pas figurer dans ce commit.

### Notes de version

- **Première version distribuée publiquement**, sous licence MIT (`LICENSE`). Génération recommandée
  depuis l'URL Git du dépôt publié (`copier copy --vcs-ref v0.6.0 <URL Git> …`), qui permet ensuite
  `copier update` depuis n'importe quel poste.
- **Mises à jour Copier encadrées** : diagnostic en lecture seule après `copier update`
  (`scripts/check_update.py`), paramètres structurants (`project_name`, `package_name`, `database`)
  protégés, nouvelles variables d'environnement ajoutées par `init_env.py --add-missing`, fins de ligne LF
  imposées. Copier **9.19.1** minimum.
- **Projets `v0.4.0` / `v0.5.0`** : première mise à jour vérifiée (SQLite et PostgreSQL, projets
  personnalisés, données conservées). Suivre la procédure du `README.md` du projet généré, sur une branche
  dédiée, après une sauvegarde de la base ; voir les interventions manuelles ci-dessous.
- Aucun changement du code Django ou React, des migrations ni des dépendances du projet généré (seul
  son `README.md` précise la version de Node.js requise).

### Améliorations

- `ae19607` — Fins de ligne LF imposées dans les projets générés (`.gitattributes`), y compris avec
  `core.autocrlf=true` sous Windows : plus de modifications artificielles lors de `copier update`.
- `c2ac762` — Tests de `copier update` entre deux versions : personnalisations React, Django et
  configuration conservées, fichiers ignorés (`.env`, base, dépendances) intacts, refus d'un dépôt
  non propre, `--pretend` sans écriture.
- `05f7e17` — Tests des migrations Django concurrentes : détection par `makemigrations --check` et
  `migrate --plan`, aucune fusion automatique ; mise en évidence du danger de `--conflict rej`.
- `e44718d` — `scripts/check_update.py` : diagnostic **en lecture seule** après une mise à jour
  (conflits, marqueurs, `.rej`, migrations existantes modifiées, paramètres structurants, conflits de
  migrations Django sans connexion à la base). Codes de sortie : 0 aucun problème, 1 avertissements,
  2 erreurs, 3 diagnostic impossible ; `DIAGNOSTIC INCOMPLET` si Django n'a pas pu être interrogé.
- `3bb6f2e` — Protection des paramètres structurants (`project_name`, `package_name`, `database`) :
  tout changement pendant `copier update` ou `copier recopy` est refusé **avant écriture** (verrou
  `structure_lock` ; anciennes réponses pour les projets générés sans verrou). Version minimale de
  Copier relevée à 9.19.1.
- `91a2379` — `scripts/init_env.py` signale les variables d'environnement ajoutées par le modèle et
  `init_env.py --add-missing` les ajoute à `backend/.env` sans modifier les valeurs existantes ;
  `check_update.py` signale les variables manquantes.
- `c0254a0` — Documentation (lot E2.6) : génération depuis un tag, procédure de mise à jour, récupération
  après incident, sauvegarde SQLite et PostgreSQL ; tests documentaires (`tests/test_documentation.py`).
- `7728171` — Tests de mise à jour des **vraies** versions `v0.4.0` et `v0.5.0` vers la version courante
  (`tests/test_version_upgrade.py` : SQLite et PostgreSQL, projet non personnalisé, personnalisé, avec
  application métier ; copie de travail CRLF et PostgreSQL réel dans la suite complète) ; documentation de
  la génération par chemin absolu et des effets des fins de ligne sous Windows.
- Commit de publication — Distribution publique : licence MIT (`LICENSE`), génération depuis l'URL Git du
  dépôt publié et prérequis détaillés dans le `README.md`.

### Corrections

- `e44718d` — Le diagnostic n'utilise plus `git diff`, qui pouvait réécrire `.git/index` juste après
  une mise à jour : commandes Git de plomberie en lecture seule.
- `7728171` — Documentation : la génération utilisait `copier copy . …` ; Copier enregistre alors
  `_src_path: .`, et `copier update` lancé depuis le projet échoue. Génération documentée avec un chemin
  absolu (`copier copy "$PWD" …`).
- `4685d39` — Tests de mise à jour des versions publiées : chaque préparation utilise un dossier neuf ; deux
  tests de la suite complète réutilisaient le dossier d'un autre test, et Copier attendait alors une
  confirmation interactive (échec sans console). Aucun effet sur les projets générés.
- Commit de publication — `README.md` du projet généré : Node.js 20.19+ ou 22.12+ (exigence de Vite 8), au
  lieu de « Node.js 20+ ».

### Changements nécessitant une intervention manuelle

À la première mise à jour d'un projet `v0.4.0` ou `v0.5.0` vers `v0.6.0` :

- Le projet doit être un dépôt Git **propre** ; travailler sur une branche dédiée.
- Après `copier update --skip-answered --defaults` : lancer `python scripts/check_update.py`, résoudre
  les conflits signalés, puis `python scripts/init_env.py --add-missing`.
- Renseigner **à la main** les variables signalées « à configurer manuellement » (jamais de valeur
  d'exemple recopiée pour elles).
- Relire et appliquer les migrations après une sauvegarde de la base.
- Projet généré avec `copier copy . …` (`_src_path: .`) : lancer `copier update` depuis le dossier du
  générateur avec le chemin absolu du projet (`(Resolve-Path ..\projet).Path`), à chaque mise à jour, sans
  modifier `.copier-answers.yml`.
- Windows (`core.autocrlf=true`), copie de travail en CRLF : `git status` peut afficher des dizaines de
  fichiers modifiés par leurs seules fins de ligne ; vérifier avec `git diff --cached --name-status` après
  `git add -A` (seuls les vrais changements sont enregistrés). Les fichiers de l'utilisateur peuvent rester
  en CRLF dans la copie de travail, sans effet sur le dépôt.

### Limitations connues

- `copier update` peut produire des conflits et renvoie 0 malgré eux : seul le diagnostic et la revue
  de `git status` / `git diff` font foi. `--conflict rej` peut remplacer une migration déjà appliquée.
- Le verrou structurel protège contre les changements accidentels ; un contournement délibéré n'est
  détecté qu'après coup par `check_update.py`.
- `--add-missing` : classification des secrets par règles déterministes **non exhaustive** (une valeur
  sensible sous un nom anodin, sans motif reconnaissable, serait recopiée).
- **Création initiale** de `backend/.env` (comportement de `v0.5.0`, inchangé) : seules `SECRET_KEY` et
  `POSTGRES_PASSWORD` sont générées ; les autres valeurs d'exemple sont recopiées, y compris pour une
  variable sensible au nom atypique. `--add-missing` (mise à jour) est plus strict.
- Une variable renommée par le modèle, ou dont la valeur d'exemple change, n'est jamais propagée aux
  `.env` existants. `frontend/.env` n'est pas géré (signalement seulement).
- `_src_path` relatif : le contournement évite le comportement de Copier sans le corriger ; il est à
  répéter à chaque mise à jour des projets concernés.
- PostgreSQL : la conservation des données lors de la mise à jour depuis `v0.4.0` / `v0.5.0` n'est vérifiée
  sur une base réelle que dans la suite complète, avec Docker.
- Projets générés depuis un **dossier local** du générateur (dont tous les projets `v0.4.0` / `v0.5.0`) :
  ils enregistrent son chemin **local absolu** (`_src_path`) ; déplacer ou renommer ce dossier, ou mettre
  à jour depuis un autre poste, fait échouer `copier update`. Les projets générés depuis l'URL Git du dépôt
  publié ne sont pas concernés.
- Le parcours depuis l'URL Git publique n'est pas couvert par les tests du générateur (dépôts Git locaux) :
  il est à vérifier manuellement après la publication du dépôt.

---

## [0.5.0] — 2026-11-21

Tag `v0.5.0` (commit `a42997e`) : « Lot E1 valide : initialisation securisee des environnements ».

### Améliorations

- `a42997e` — `scripts/init_env.py` : crée `backend/.env` à partir de `backend/.env.example` avec une
  `SECRET_KEY` (et, pour PostgreSQL, un `POSTGRES_PASSWORD`) générée, jamais affichée ; n'écrase jamais
  un `.env` existant ; écriture atomique ; droits `0600` sous Linux et macOS.

### Changements nécessitant une intervention manuelle

- Projets existants : `backend/.env` n'est pas modifié ; lancer `python scripts/init_env.py` pour
  vérifier les secrets restés à leur valeur d'exemple.

### Limitations connues

- Seules `SECRET_KEY` et `POSTGRES_PASSWORD` sont générées ; les autres valeurs d'exemple sont recopiées.

---

## [0.4.0] — 2026-11-21

Tag `v0.4.0` (commit `e8b8fb8`) : « Lot D validé : SQLite et PostgreSQL ». Première version publiée du
générateur Copier (lots A à D).

### Améliorations

- `7cbe014`, `083c396` — Préparation du boilerplate et générateur Copier minimal.
- `692467c` — Génération configurable : nom technique, nom affiché, package Django, ports.
- `e8b8fb8` — Choix de la base : SQLite (défaut) ou PostgreSQL (`compose.yaml`, `DATABASE_URL`
  obligatoire et validée, psycopg 3).

### Limitations connues

- Mise à jour par `copier update` non outillée (ni diagnostic, ni protection des paramètres
  structurants, ni fins de ligne imposées).

Historique antérieur au générateur (boilerplate) : `87c7b64`, `a967edb`, `8a0a294`, `688fb97`,
`9235472`, `b7316ff`.
