# varstar-pipeline

Chercher des **étoiles variables** dans des images astronomiques prises avec N.I.N.A., avec **une seule
commande** : des images brutes au rapport.

```
images brutes N.I.N.A. → calibration (Siril) → astrométrie → photométrie différentielle
                       → détection d'étoiles variables → rapport HTML en français
```

Le résultat :
- les **courbes de lumière** de toutes les étoiles mesurables du champ (jusqu'à G ≈ 14,5 par défaut) ;
- une liste d'étoiles **candidates variables**, comparée au catalogue VSX : variables déjà connues ou
  nouvelles candidates, avec leur période quand elle est mesurable ;
- un **rapport** lisible, qui montre aussi la qualité de chaque nuit : calibration, images écartées et
  pourquoi, conseils pour la prochaine séance.

C'est une chaîne **scientifique**, séparée du traitement des « belles images » (PixInsight…) :
- les images ne sont ni empilées, ni alignées, ni retouchées ; chaque image est mesurée telle qu'elle
  sort de la calibration ;
- les fichiers bruts ne sont **jamais modifiés** ; tout est écrit dans un dossier de travail à part.

Cadre actuel : caméra monochrome (testé avec une ZWO ASI294MM Pro), acquisition N.I.N.A., filtres
quelconques (y compris Hα / OIII / SII), macOS.

## Prérequis

| Outil | Version | Installation |
|---|---|---|
| macOS | récent | — |
| Python | 3.11 ou plus récent | `brew install python@3.13` |
| Siril | 1.4 ou plus récent (testé avec 1.4.5) | [siril.org](https://siril.org/download/), dans `/Applications` |
| Internet | à la première exécution | catalogues Gaia DR3 et VSX, ensuite gardés en cache |

Siril sert à construire les masters et à calibrer les images. `inventory`, `check` et `report`
fonctionnent sans lui.

## Installation

Depuis le dossier du projet :

```bash
tools/setup.sh
```

Le script peut être relancé sans risque. Il :
1. crée l'environnement Python `.venv/` ;
2. installe la commande `varstar` ;
3. crée un `config.yaml` de départ s'il n'existe pas ;
4. lance `varstar doctor`, qui vérifie l'installation et indique quoi corriger si quelque chose manque.

Ensuite, **dans chaque nouveau terminal** :

```bash
source .venv/bin/activate
```

Vérification :

```bash
varstar doctor -c config.yaml
```

Une ligne par contrôle : Python, configuration, Siril, bibliothèque de masters, et chaque serveur Gaia et
VSX. Le cadre final dit si tout est prêt, et sinon quoi corriger. À relancer après un changement de
`config.yaml`, ou quand un calcul s'arrête sur une erreur réseau.

<details>
<summary>Installation à la main (sans le script)</summary>

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
varstar doctor
```
</details>

## Configuration

Tous les réglages ont une valeur par défaut raisonnable. Votre `config.yaml` ne contient que ce qui
diffère. Au départ, il peut être vide.

Les réglages à regarder la première fois :

| Clé | Pourquoi |
|---|---|
| `paths.siril_cli` | Si Siril n'est pas dans `/Applications`. |
| `paths.library` | Où ranger les masters (darks, flats) et le cache des catalogues ; par défaut `~/varstar_library`, partagé entre toutes les cibles. |
| `site.lat`, `site.lon` | Si vos en-têtes FITS n'ont pas `SITELAT` / `SITELONG`. |
| `runtime.processes` | Nombre de calculs en parallèle (6 par défaut). |

Exemple :

```yaml
paths:
  library: ~/Astro/varstar_library
site:
  lat: 48.8
  lon: 2.3
runtime:
  processes: 8
```

> **Important** : passer le fichier à **chaque** commande avec `-c config.yaml`. Sans cette option,
> seuls les réglages par défaut s'appliquent
> ([issue #49](https://github.com/splanquart/varstar-pipeline/issues/49)).

Toutes les clés, section par section : [docs/CONFIGURATION.md](docs/CONFIGURATION.md). Les défauts,
commentés : [config.example.yaml](config.example.yaml).

## Première exécution

On donne à `varstar` le **dossier racine** des images d'une cible, avec ses lights, darks, flats et
darks de flat, quelle que soit leur organisation en sous-dossiers. Les fichiers sont reconnus
**d'après leurs en-têtes FITS**, pas d'après les noms de dossiers. Dans les exemples ci-dessous, ce
dossier est `~/Pictures/NGC1499/YEAR_2021`.

**1. Inventaire** : quelques secondes, rien n'est calculé.

```bash
varstar inventory ~/Pictures/NGC1499/YEAR_2021 -c config.yaml
```

Pour chaque nuit et chaque filtre, il affiche un **niveau de calibration** :
- **A** : calibration complète ;
- **B** : repli, par exemple un dark d'une autre pose remis à l'échelle ;
- **C** : calibration incomplète, mesures moins fiables.

Il liste aussi les darks manquants. Le détail est dans `inventory.md`, dans le dossier de travail.

**2. Contrôles qualité** : quelques minutes. Avec `--headers-only` : quelques secondes.

```bash
varstar check ~/Pictures/NGC1499/YEAR_2021 -c config.yaml
```

Il signale ce qui pourrait fausser les mesures, avec un conseil pour la prochaine séance : température
du capteur, mise au point, buée, fuite de lumière, poussières… À lancer **dès le lendemain d'une
séance**. Le rapport est `qa/qa.md`.

**3. Pipeline complet**

```bash
varstar run ~/Pictures/NGC1499/YEAR_2021 -c config.yaml
```

Pour un premier essai, une seule nuit suffit : `--sessions sept06` (nom du dossier `SESSION_sept06`)
ou `--sessions 2021-09-06` (date du soir de la nuit).

Durée, mesurée sur le jeu de référence (une saison, ≈ 190 images de 300 s, 6 processus) : environ
10 min la première fois, moins de 30 s pour une relance sans changement. En relançant, seules les étapes dont
les entrées ou les réglages ont changé sont refaites.

**4. Ouvrir le rapport**

```bash
open ~/Pictures/NGC1499/varstar_work/YEAR_2021/report.html
```

## Où sont les résultats

Le dossier de travail est par défaut **à côté** du dossier source :
`<dossier source>/../varstar_work/<nom du dossier>`. On peut le choisir avec `--workdir` ou avec
`paths.workdir`.

| Fichier | Contenu |
|---|---|
| `report.html` | **Le rapport** : résumé, qualité par nuit, images écartées, candidates, courbes de lumière, vignettes. |
| `results/candidates.csv` | Candidates variables : identifiant Gaia, position, amplitude, période, statut VSX. |
| `results/known_variables.csv` | Variables VSX du champ : retrouvées ou non, et pourquoi. |
| `results/folded/` | Courbe de lumière de chaque candidate (brute, et repliée sur sa période). |
| `photometry/lightcurves.parquet` | Toutes les courbes de lumière, à ouvrir avec pandas. |
| `inventory.md`, `qa/qa.md` | Inventaire et contrôles qualité. |
| `config.used.yaml`, `provenance.json` | Configuration et versions utilisées, origine de chaque fichier (reproductibilité). |
| `logs/` | Journaux détaillés, un par étape. |

La liste complète : [docs/SPEC.md §4.10](docs/SPEC.md).

## Usages courants

| Je veux… | Commande |
|---|---|
| ajouter une nouvelle nuit | Relancer `varstar run <dossier> -c config.yaml` : seule la nouvelle nuit est calibrée et mesurée ; les étapes globales (différentiel, détection) sont refaites. |
| vérifier l'installation et les serveurs | `varstar doctor -c config.yaml` |
| savoir quels darks refaire | `varstar darks-todo <dossier> -c config.yaml` |
| relancer après avoir changé un réglage de détection | `varstar run <dossier> -c config.yaml --from detect` |
| ne traiter que certains filtres | `--filters H,S` |
| tout recalculer | `--force` |
| régénérer le rapport sans rien recalculer | `varstar report <workdir>` |
| connaître la sensibilité (plus petite amplitude détectable) | `varstar inject <workdir>` puis `varstar report <workdir>` |

Toutes les commandes et options : [docs/CLI.md](docs/CLI.md).

## En cas de problème

| Message ou symptôme | Que faire |
|---|---|
| `command not found: varstar` | Activer l'environnement : `source .venv/bin/activate`. Si cela ne suffit pas, `python3 tools/doctor.py` dit ce qui manque (`.venv` ou bibliothèques). |
| `varstar ne peut pas démarrer` | Une bibliothèque Python manque, par exemple après une mise à jour du projet : relancer `tools/setup.sh`. |
| `siril-cli introuvable` | Lancer `varstar doctor -c config.yaml`, qui cherche Siril sur l'ordinateur. Installer Siril, ou indiquer son chemin dans `paths.siril_cli`. |
| Fenêtre macOS « Python a quitté de manière imprévue » pendant la calibration | Bogue connu de Siril, contourné par `siril.python_init_guard: auto` (défaut) ([issue #1](https://github.com/splanquart/varstar-pipeline/issues/1)). |
| `Configuration invalide : …` | La clé est nommée dans le message ; voir [docs/CONFIGURATION.md](docs/CONFIGURATION.md). |
| Mes réglages ne sont pas pris en compte | Vérifier que `-c config.yaml` est bien passé ; comparer avec `<workdir>/config.used.yaml`. |
| Un contrôle demande si « tout le train optique » a tourné | Répondre dans `astrometry.whole_train_rotation_nights`, par exemple `{2021-09-02: true}`. |
| Erreur réseau à l'étape `astrometry` ou `catalog` | Les services Gaia et VizieR sont parfois indisponibles ou trop lents ; `varstar doctor` dit lesquels répondent. Plusieurs serveurs sont essayés (`astrometry.tap_urls`, `catalog.vsx_urls`). Relancer plus tard avec `--from astrometry`, ou fournir le catalogue sous forme de fichier CSV (`astrometry.catalog`, `catalog.source`). |
| Une nuit est en niveau C | Voir `inventory.md` (dark ou flat manquant) et `varstar darks-todo`. |

## Pour les développeurs

Le code suit une architecture hexagonale :
- règles métier pures dans `domain/` ;
- cas d'usage et ports dans `application/` ;
- accès aux fichiers, à Siril et aux catalogues dans `adapters/` ;
- commandes dans `cli/`.

Documents de référence :

| Document | Contenu |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Couches, ports, où placer quoi, marche à suivre pour une nouvelle fonction. |
| [docs/SPEC.md](docs/SPEC.md) | Spécification fonctionnelle et technique du pipeline, étape par étape. |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Choix de méthode tranchés, et leur justification. |
| [docs/QA_CHECKS.md](docs/QA_CHECKS.md) | Contrôles qualité précoces. |
| [docs/DATA_NGC1499_2021.md](docs/DATA_NGC1499_2021.md) | Jeu de données de référence. |
| [CLAUDE.md](CLAUDE.md) | Règles du projet : photométrie, conventions, déroulement d'une issue. |

Tests :

```bash
pytest                    # tests unitaires et de bout en bout sur des images synthétiques
pytest -m siril           # tests qui appellent le vrai siril-cli
tools/check_coverage.sh   # couverture par couche (seuils bloquants)
```

Le travail à faire est suivi dans les [issues GitHub](https://github.com/splanquart/varstar-pipeline/issues).
