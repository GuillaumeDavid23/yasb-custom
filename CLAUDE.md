# Contexte du projet (à lire en premier)

Bureau Windows de Guillaume David (Hexoria) : fork français de YASB, branche `fr-2.0.9`,
plus un pack Rainmeter. Ce fichier résume tout le travail fait avec Claude pour qu'une
nouvelle conversation reprenne sans rien perdre. L'entretien du fork est dans
`MAINTENANCE.md`.

## Règles de travail

- Tout en français : interface, commits, commentaires, noms de variables ajoutées.
- Jamais de tiret cadratin dans les textes écrits pour Guillaume.
- Commits signés `Guillaume David <pro@hexoria.fr>`, push sur `fr-2.0.9` : le PC
  applique le commit dès que « Vérification du code » est verte (une minute environ) et
  redémarre YASB seul (mode dev). Un commit qui plante au démarrage est annulé tout seul.
- Un texte venu de Guillaume ou d'une appli (tâche, projet, titre...) se donne à Qt avec
  `brut(...)`, sinon il est traduit. Un fichier de réglages s'écrit avec `core/utils/fichiers.py`.
- Vérifier avant de pousser : `ruff check`, compilation. Un fichier qui ne compile pas
  ne déclenche aucun redémarrage sur le PC.
- Ne jamais afficher ni saisir `HA_TOKEN` (dans `~/.config/yasb/.env`).
- Home Assistant : ne jamais toucher à `switch.pc_bureau` (coupe le courant du PC).
  Portail et arrêt du PC passent par une confirmation.
- Les blocs ajoutés à `styles.css` vont toujours avant le marqueur `/* THEME-NUIT:DEBUT`.
- Avant d'ajouter à `.env`, s'assurer que le fichier finit par un retour à la ligne.

## Le PC

| Élément | Emplacement |
|---|---|
| Sources (mode dev) | `C:\Users\Compte pro\Documents\Dev\yasb-custom` |
| Config, style, thème nuit, .env, journal | `C:\Users\Compte pro\.config\yasb\` (`config.yaml`, `styles.css`, `theme-nuit.css`, `.env`, `yasb.log`) |
| Icônes dessinées | `.config\yasb\icones\` (claude-mono, keychron, maison/volet, fenetre, portail) |
| État du dock, favoris projets | `.config\yasb\dock.json`, `.config\yasb\projets.json` |
| Entités Home Assistant utiles | `.config\yasb\ha-entites.txt` |
| Pack bureau | `Pictures\Pack-Bureau` (Mettre-a-jour.cmd, Actualiser-Projets.cmd, Nettoyer-Terminal.cmd, Generer-Projets.ps1, fonds jour/nuit) |
| Rainmeter | `Documents\Rainmeter\Skins\Hexoria` |
| Projets WSL | `\\wsl.localhost\Ubuntu\home\volkyrias\project\<nom>` |

Lancement : tâche planifiée « YASB (dev) » à l'ouverture de session (`.venv` +
`pythonw main.py`, Python 3.14), 5 s après la connexion. Le dossier Démarrage n'est plus
utilisé pour YASB : Windows y retarde les programmes d'environ 1 min 40, ce qui faisait
croire que YASB ne démarrait pas. Les anciens raccourcis (YASB (dev), YASB installé, bulle
Hexa) sont rangés dans `.config\yasb\demarrage-retire`. Les fenêtres YASB appartiennent à
`pythonw.exe`. La skin Rainmeter `Hexoria\Projets` est désactivée (remplacée par le widget
Projets) ; seule `Hexoria\Centre` reste active.

## Ce que le fork ajoute

| Domaine | Fichiers |
|---|---|
| Traduction (setters Qt et `QPainter.drawText` interceptés) | `core/utils/traduction.py`, `translations/fr.json` |
| Mode dev : rechargement, mesure CPU/RAM, profileur | `core/utils/mode_dev.py` |
| Mises à jour vérifiées avant d'être appliquées, retour au dernier code sain après un plantage (`.config/yasb/mise-a-jour.json`) | `core/utils/mises_a_jour_dev.py`, `secours.py` |
| `.env` fait foi à chaque redémarrage | `env.py` |
| Thème jour/nuit sur le soleil (Boufflers), fonds d'écran | `core/utils/theme_auto.py` |
| Barre Windows cachée (`YASB_HIDE_TASKBAR`) | barre_windows |
| Fenêtres : fondu + glissement 180 ms, menus qui se ferment au clic ailleurs | `core/utils/utilities.py` (PopupWidget) |
| Dock façon macOS : zoom centré, réordonnancement, menu clic droit, se cache sous les fenêtres, ignore les autres bureaux virtuels. Une appli épinglée ouverte a un point sous l'icône, un clic ramène sa fenêtre, et la barre des tâches ne la montre plus en double (`hide_dock_apps`, champ `process` si `launch` ne suffit pas). Au survol, aperçu de toutes ses fenêtres (`preview`). Une appli retirée du dock revient dans la barre des tâches | widget applications, `services/dock/epingles.py`, `services/dock/apercu.py`, `window_flags.hide_on_overlap` |
| Sessions Claude Code : clic vers l'onglet Windows Terminal (UI Automation) ou le fil claude.ai (session à distance), nom tiré du fil | `widgets/yasb/claude_sessions.py`, `services/claude_sessions/terminal.py` |
| Mémoire : RAM WSL, vider le cache, arrêter WSL | `widgets/services/memoire/section.py` |
| Home Assistant : Maison (jauge thermostat, énergie, Tempo, bureau, commandes, scripts) et Appareils (batteries téléphone, montre, écouteurs). Hors ligne après deux relevés ratés : mention dans la barre et heure des dernières valeurs | `widgets/yasb/home_assistant.py`, `widgets/services/home_assistant/client.py` |
| Tâches : ajout et modification directement dans la liste (champ en haut, catégories en puces, Entrée pour ajouter en rafale), plus de fenêtre séparée | `widgets/yasb/todo.py` (`CompositeurTache`) |
| Barre du haut allégée : le Grouper replie les outils derrière « ••• », `collapse_options.auto_show` fait réapparaître ceux qui ont quelque chose à signaler (`BaseWidget._signaler_utile`) | `widgets/yasb/grouper.py`, `widgets/base.py` |
| Fenêtre active : menu (agrandir, réduire, copier le titre, emplacement, fermer) | `widgets/yasb/active_window.py` |
| Projets WSL : recherche, branche git, favoris, Claude / VS Code / PhpStorm / dossier, chrono de facturation (`chrono.json`) arrêté par une veille, reprise proposée et jamais automatique | `widgets/yasb/projets.py`, `widgets/services/chrono/chrono.py` |
| Alertes : jour rouge Tempo (pastille + notification la veille), quota Claude à 80 % | `home_assistant.py`, `claude_usage.py` (`tempo-alerte.json`, `claude-alertes.json`) |
| Mises à jour depuis les releases du fork, winget réparé | update service |
| Entretien : vérification à chaque push, suivi hebdo de l'officiel | `.github/workflows/`, `.fork/base-officielle` |

Barre de droite, dans l'ordre : sessions, claude, serveurs, tâches, pomodoro, météo,
maison, appareils, cpu, mémoire, mises à jour, recherche, notifications, systray, volume.

## Matériel et environnement

Galaxy S26 Ultra, Galaxy Watch9, Galaxy Buds, Sony XM6 (batteries via l'app Home
Assistant), clavier Keychron (Launcher en appli Chrome dans le dock, Edge non installé),
Home Assistant sur `192.168.1.114:8123`, Claude Code et Docker sous WSL Ubuntu.

## Pistes non encore faites

« Faire sonner mon téléphone », alarme et portail dans la barre, GitLab (MR), mode
soirée, GPU, NAS UGREEN, Stream Deck. Styles à ajouter dans styles.css : `.projets-menu`
(`.chrono-recap`, `.open.chrono`, `.retry`, `.empty.error`), `.projets-widget .chrono`,
`.claude-usage .widget-container.alerte`, `.ha-maison .hors-ligne`, `.ha-menu .hors-ligne`.

À faire côté GitHub par Guillaume : branche par défaut `fr-2.0.9`, autoriser Actions à
créer des pull requests.
