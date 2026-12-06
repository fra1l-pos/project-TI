#!/usr/bin/env bash
# Respaldo local del proyecto (SIN secretos ni entornos virtuales).
# Uso: ./scripts/snapshot.sh "descripcion-corta"
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESC="${1:-snapshot}"
STAMP="$(date +%Y%m%d-%H%M%S)"
SAFE_DESC="$(printf '%s' "$DESC" | tr '[:upper:]' '[:lower:]' | tr ' ' '-' | tr -cd 'a-z0-9._-')"
OUT_DIR="$ROOT/backups"
OUT="$OUT_DIR/proyectoParaITI_n8n-${STAMP}-${SAFE_DESC}.tar.gz"

mkdir -p "$OUT_DIR"

tar -czf "$OUT" \
  -C "$ROOT" \
  --exclude='./backups' \
  --exclude='./app/.venv' \
  --exclude='./.venv' \
  --exclude='./node_modules' \
  --exclude='./app/node_modules' \
  --exclude='./app/__pycache__' \
  --exclude='./**/__pycache__' \
  --exclude='./app/db.sqlite3' \
  --exclude='./app/media' \
  --exclude='./.env' \
  --exclude='./app/.env' \
  --exclude='./.git' \
  --exclude='./app/.git' \
  .

echo "OK: $OUT"
du -h "$OUT" | awk '{print "Tamaño:", $1}'
echo "Nota: .env NO se incluye. Respaldar secretos por separado y de forma segura."
