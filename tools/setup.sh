#!/usr/bin/env bash
# Installation de varstar-pipeline (macOS) — peut être relancé sans risque.
#
#   tools/setup.sh            environnement .venv, paquet varstar + outils de test, vérification de Siril,
#                             config.yaml de départ s'il n'existe pas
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
    "$VENV/bin/python" - <<'EOF_PY' || fail "config.yaml est invalide : corriger la clé citée (docs/CONFIGURATION.md)."
import sys
from varstar.adapters.config_loader import load_settings
from varstar.domain.settings import SettingsError
try:
    load_settings("config.yaml")
except SettingsError as exc:
    print(f"  {exc}", file=sys.stderr)
    sys.exit(1)
EOF_PY
    ok "config.yaml existant conservé et valide"
    CREATED_CONFIG=""
else
    CREATED_CONFIG=1
fi

# 4. Siril ------------------------------------------------------------------------------------------
say "4/4 Siril"
# Chemin effectif : config.yaml s'il existe, sinon les défauts (paths.siril_cli).
SIRIL="$("$VENV/bin/python" - <<'EOF_PY'
from pathlib import Path
from varstar.adapters.config_loader import load_settings
cfg = load_settings("config.yaml" if Path("config.yaml").is_file() else None)
print(Path(cfg.paths.siril_cli).expanduser())
EOF_PY
)"
FOUND_SIRIL=""
if [[ -x "$SIRIL" ]]; then
    FOUND_SIRIL="$SIRIL"
else
    for candidate in "$HOME/Applications/Siril.app/Contents/MacOS/siril-cli" "$(command -v siril-cli 2>/dev/null || true)"; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            FOUND_SIRIL="$candidate"
            break
        fi
    done
    if [[ -n "$FOUND_SIRIL" && -z "$CREATED_CONFIG" ]]; then
        warn "siril-cli absent de $SIRIL mais trouvé ici : $FOUND_SIRIL"
        warn "l'indiquer dans config.yaml :  paths: { siril_cli: $FOUND_SIRIL }"
    fi
fi
if [[ -n "$FOUND_SIRIL" ]]; then
    VERSION="$("$FOUND_SIRIL" --version 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)"
    if [[ -z "$VERSION" ]]; then
        warn "version de Siril illisible ($FOUND_SIRIL)"
    elif [[ "$(printf '%s\n1.4.0\n' "$VERSION" | sort -V | head -1)" != "1.4.0" ]]; then
        warn "Siril $VERSION : version 1.4 ou plus récente attendue (testé avec 1.4.5)"
    else
        ok "Siril $VERSION : $FOUND_SIRIL"
    fi
else
    warn "Siril introuvable ($SIRIL). L'installer depuis https://siril.org (version 1.4 ou plus récente) ;"
    warn "inventory, check et report fonctionnent sans lui ; run en a besoin."
fi

if [[ -n "$CREATED_CONFIG" ]]; then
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

say ""
say "Installation terminée. Pour commencer :"
say "  source .venv/bin/activate"
say "  varstar inventory <dossier des images brutes> -c config.yaml"
say "La suite pas à pas : README.md, section « Première exécution »."
