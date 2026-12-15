#!/usr/bin/env bash
# Installation de varstar-pipeline (macOS) — peut être relancé sans risque.
#
#   tools/setup.sh            environnement .venv, paquet varstar + outils de test, config.yaml de départ
#                             s'il n'existe pas, puis vérification (varstar doctor)
#
# Variables : PYTHON=/chemin/python3.12 pour imposer l'interpréteur (Python >= 3.11).
# Voir README.md, section « Installation ».
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VENV="$ROOT/.venv"

say()  { printf '%s\n' "$*"; }
ok()   { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }
fail() { printf 'ERREUR : %s\n' "$*" >&2; exit 1; }

version_ok() {  # interpréteur Python >= 3.11 ?
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null
}

# 1. Python >= 3.11 ------------------------------------------------------------------------------
say "1/4 Python"
if [[ -x "$VENV/bin/python" ]] && version_ok "$VENV/bin/python"; then
    ok "environnement existant réutilisé : $VENV ($("$VENV/bin/python" --version))"
else
    if [[ -x "$VENV/bin/python" ]]; then
        fail "$VENV existe mais son Python est trop ancien ($("$VENV/bin/python" --version 2>&1)). Le supprimer (rm -rf .venv) puis relancer."
    fi
    PY=""
    for candidate in ${PYTHON:-} python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && version_ok "$candidate"; then
            PY="$(command -v "$candidate")"
            break
        fi
    done
    [[ -n "$PY" ]] || fail "aucun Python >= 3.11 trouvé. L'installer (ex. « brew install python@3.13 ») ou indiquer PYTHON=/chemin/python3.x."
    "$PY" -m venv "$VENV"
    ok "environnement créé : $VENV ($("$VENV/bin/python" --version))"
fi

# 2. Paquet varstar --------------------------------------------------------------------------------
say "2/4 Paquet varstar (mode éditable, avec les outils de test)"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -e ".[dev]"
"$VENV/bin/varstar" --help >/dev/null || fail "la commande varstar ne démarre pas (voir le message ci-dessus)."
ok "commande installée : $VENV/bin/varstar"

# 3. config.yaml ------------------------------------------------------------------------------------
say "3/4 Configuration"
if [[ -f config.yaml ]]; then
    ok "config.yaml existant conservé"
else
    # Siril hors de son emplacement habituel (défaut de paths.siril_cli) : le noter dans la configuration.
    SIRIL="$("$VENV/bin/python" -c 'from varstar.adapters.config_loader import load_settings
print(load_settings().paths.siril_cli)')"
    FOUND_SIRIL=""
    for candidate in "$SIRIL" "$HOME/Applications/Siril.app/Contents/MacOS/siril-cli" "$(command -v siril-cli 2>/dev/null || true)"; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            FOUND_SIRIL="$candidate"
            break
        fi
    done
    {
        echo "# Ma configuration varstar : seules les valeurs qui diffèrent des défauts."
        echo "# Toutes les clés : docs/CONFIGURATION.md ; défauts commentés : config.example.yaml."
        echo "# À passer à chaque commande : varstar run <dossier> -c config.yaml"
        if [[ -n "$FOUND_SIRIL" && "$FOUND_SIRIL" != "$SIRIL" ]]; then
            echo "paths:"
            echo "  siril_cli: $FOUND_SIRIL"
        else
            echo "#paths:"
            echo "#  library: ~/varstar_library   # masters partagés entre cibles"
        fi
        echo "#site:                            # si SITELAT/SITELONG manquent dans les en-têtes"
        echo "#  lat: 48.8"
        echo "#  lon: 2.3"
    } > config.yaml
    ok "config.yaml de départ créé"
fi

# 4. Vérification -------------------------------------------------------------------------------------
say "4/4 Vérification (varstar doctor ; jusqu'à une minute si des serveurs ne répondent pas)"
PROBLEMS=""
"$VENV/bin/varstar" doctor -c config.yaml || PROBLEMS=1

say ""
if [[ -n "$PROBLEMS" ]]; then
    warn "varstar est installé, mais des erreurs restent à corriger (ci-dessus)."
    warn "Vérifier à nouveau ensuite : .venv/bin/varstar doctor -c config.yaml"
    say ""
fi
say "Installation terminée. Pour commencer :"
say "  source .venv/bin/activate"
say "  varstar inventory <dossier des images brutes> -c config.yaml"
say "La suite pas à pas : README.md, section « Première exécution »."
