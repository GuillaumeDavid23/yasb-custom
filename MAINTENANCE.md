# Entretien du fork yasb-custom

Fork de [amnweb/yasb](https://github.com/amnweb/yasb) en français, adapté au bureau Hexoria.

## Branches

| Branche | Rôle |
|---|---|
| `fr-2.0.9` | Branche de travail. Le PC la suit en direct (mode dev). |
| `maj/vX.Y.Z` | Créées automatiquement pour intégrer une nouvelle version officielle. |
| `main` | Copie de l'officiel, non utilisée. |

La base officielle actuelle est notée dans `.fork/base-officielle`.

## Au quotidien : le mode dev

YASB tourne sur le PC depuis `Documents\Dev\yasb-custom`, lancé par la tâche
planifiée « YASB (dev) » à l'ouverture de session. Réglages dans `~/.config/yasb/.env` :

| Variable | Effet |
|---|---|
| `YASB_DEV_RELOAD=1` | Redémarre YASB dès qu'un fichier du code change. Un fichier qui ne compile pas n'entraîne aucun redémarrage. |
| `YASB_DEV_PULL` | Cherche les commits du fork toutes les 30 s et applique ceux qui sont vérifiés (activé par défaut, `0` pour couper). |
| `YASB_DEV_MESURE` | Note CPU et RAM de YASB toutes les 30 s dans `yasb.log` (activé par défaut). |
| `YASB_DEV_PROFIL=1` | Profil d'une minute au démarrage : ce qui occupe le thread principal. |
| `YASB_LANGUAGE=fr` | Interface en français. |
| `YASB_HIDE_TASKBAR=1` | Cache la barre des tâches Windows tant que YASB tourne. |
| `YASB_THEME_AUTO=1` | Thème jour/nuit calé sur le soleil (style de nuit : `~/.config/yasb/theme-nuit.css`). |
| `YASB_FOND_JOUR`, `YASB_FOND_NUIT` | Fonds d'écran de jour et de nuit. |
| `YASB_THEME_FORCE=jour\|nuit` | Fige la période, pour régler le thème. |
| `HA_URL`, `HA_TOKEN` | Accès à Home Assistant (widgets Maison et Appareils). |

Une modification poussée sur `fr-2.0.9` arrive donc sur le PC en une minute environ :

1. Le PC attend que « Vérification du code » soit verte. Rouge : rien n'est appliqué. Sans
   réponse de GitHub en cinq minutes, le contrôle local (compilation, JSON) décide seul.
2. Si le nouveau code plante dans sa première minute, YASB revient au dernier commit qui a
   tenu, affiche une notification et attend le commit suivant. L'état est dans
   `~/.config/yasb/mise-a-jour.json` (`bon`, `refuse`) ; effacer `refuse` pour réessayer.

Un blocage ou un plantage brutal de Windows, sans erreur Python, n'est pas rattrapé.

## Vérifications automatiques

- **Vérification du code** (à chaque push et pull request) : ruff sur les erreurs
  bloquantes, compilation de tout `src`, validité de `translations/*.json`.
- **Suivi de YASB officiel** (chaque lundi, ou à la demande dans l'onglet Actions) :
  si une nouvelle version 2.x sort, la fusionne sur `maj/<version>` et ouvre une pull
  request. En cas de conflit, rien n'est poussé, le job échoue (e-mail de GitHub) et
  son résumé liste les fichiers à reprendre.

Les versions 3.x (réécriture en QML) ne sont pas suivies automatiquement.

## Intégrer une nouvelle version officielle

1. Ouvrir la pull request « Intégrer YASB vX.Y.Z » et attendre la vérification verte.
2. Lire les notes de version, repérer les nouveaux textes anglais.
3. Compléter `src/translations/fr.json` sur la branche `maj/...`.
4. Fusionner : le PC se met à jour seul.

En cas de conflit, à la main :

```
git fetch https://github.com/amnweb/yasb.git --tags
git checkout -b maj/vX.Y.Z fr-2.0.9
git merge vX.Y.Z          # résoudre les conflits, garder nos ajouts
echo vX.Y.Z > .fork/base-officielle
git commit -am "Base officielle : vX.Y.Z"
git push origin maj/vX.Y.Z   # puis pull request vers fr-2.0.9
```

## Version stable installable (.msi)

Onglet **Actions > Version française (installateur) > Run workflow**. La release
`fr-N` contient `yasb-fr-x64.msi`. Une version installée cherche ses mises à jour dans
les releases du fork, jamais dans l'officiel (canal `fr-N`).

Pour revenir à une version installée : installer le .msi, puis supprimer la tâche
planifiée « YASB (dev) » (`Unregister-ScheduledTask "YASB (dev)"`).

## Revenir en arrière

Sur le PC, dans `Documents\Dev\yasb-custom` :

```
git log --oneline -10          # trouver le dernier bon commit
git revert <commit>            # annule proprement, puis git push
```

Le mode dev redémarre YASB sur le code corrigé.

## Ce que le fork ajoute

- `core/utils/traduction.py`, `translations/fr.json` : interface traduisible.
- `core/utils/mode_dev.py` : redémarrage auto, mesures, profileur, captures.
- `core/utils/mises_a_jour_dev.py`, `secours.py` : mises à jour vérifiées, retour arrière automatique.
- `core/utils/fichiers.py` : écriture des réglages sans risque de fichier tronqué.
- `core/utils/barre_windows.py` : masquage de la barre des tâches Windows.
- `widgets/yasb/claude_sessions.py` + `services/claude_sessions/` : sessions Claude Code.
- `services/memoire/section.py` : WSL et plus gros consommateurs dans la fenêtre Mémoire.
- `utils/theme_auto.py` : thème jour/nuit et fond d'écran selon le soleil.
- `widgets/yasb/home_assistant.py` + `services/home_assistant/` : Maison et Appareils.
- `applications.py` : agrandissement façon dock macOS (`hover_zoom`).
- Mises à jour depuis le fork, bouton winget réparé, horloge fr-FR, sites et météo en français.
