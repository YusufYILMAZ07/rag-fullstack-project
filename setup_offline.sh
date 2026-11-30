#!/usr/bin/env bash
# =============================================================================
# Offline Ders Notu — tek komutluk yerel kurulum (macOS / Linux)
#
#   ./setup_offline.sh
#
# Yaptıkları:
#   1) Python 3.11+ ve Ollama kontrolü
#   2) backend/.venv oluşturup sürüm sabitli bağımlılıkları kurar
#   3) .env dosyasını hazırlar
#   4) bge-m3 + LLM modelini indirir (zaten kuruluysa atlar; ilk kurulumda internet gerekir)
#   5) PDF dışa aktarma için Unicode font indirmeyi dener (opsiyonel)
#
# Ortam değişkenleri: APP_OLLAMA_BASE_URL, APP_LLM_MODEL, APP_EMBEDDING_MODEL
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
VENV_DIR="$BACKEND_DIR/.venv"
MODEL="${APP_LLM_MODEL:-qwen2.5:3b}"
EMBED_MODEL="${APP_EMBEDDING_MODEL:-bge-m3}"
OLLAMA_URL="${APP_OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
OLLAMA_URL="${OLLAMA_URL%/}"
# Ollama CLI'si de aynı sunucuya konuşsun (özel bağlantı noktası/konaç verildiyse).
export OLLAMA_HOST="${OLLAMA_HOST:-$OLLAMA_URL}"

log()  { printf "\033[1;34m[setup]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[uyarı]\033[0m %s\n" "$*"; }
die()  { printf "\033[1;31m[hata]\033[0m %s\n" "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 1) ön koşullar
command -v ollama >/dev/null 2>&1 || die "Ollama bulunamadı. https://ollama.com/download adresinden kurun."

PYTHON_BIN=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done
[ -n "$PYTHON_BIN" ] || die "Python 3.11+ bulunamadı (brew install python@3.11)."
log "Python: $($PYTHON_BIN --version) ($PYTHON_BIN)"

# ---------------------------------------------------------------- 2) venv + paketler
if [ ! -d "$VENV_DIR" ]; then
  log "Sanal ortam oluşturuluyor: $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install --upgrade pip wheel >/dev/null
log "Bağımlılıklar kuruluyor (birkaç dakika sürebilir)…"
"$VENV_DIR/bin/pip" install -r "$BACKEND_DIR/requirements-dev.txt"

# ---------------------------------------------------------------- 3) .env
if [ ! -f "$ROOT_DIR/.env" ] && [ ! -f "$BACKEND_DIR/.env" ]; then
  cp "$BACKEND_DIR/.env.example" "$ROOT_DIR/.env"
  log ".env oluşturuldu (varsayılan: $MODEL, num_ctx=4096)"
else
  log ".env mevcut, dokunulmadı"
fi

# ---------------------------------------------------------------- 4) Ollama
# `ollama list` her çağrıda sunucuya sorar; indirilmiş modelleri atlayarak
# çevrimdışı/tekrar kurulumda gereksiz indirme ve internet beklemesi önlenir.
INSTALLED_MODELS=""
model_installed() {
  local wanted="$1" wanted_name wanted_tag name installed_name installed_tag
  wanted_name="${wanted%%:*}"
  wanted_tag="${wanted#*:}"
  if [ "$wanted_tag" = "$wanted" ]; then
    wanted_tag="latest"
  fi
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    installed_name="${name%%:*}"
    installed_tag="${name#*:}"
    if [ "$installed_tag" = "$name" ]; then
      installed_tag="latest"
    fi
    if [ "$installed_name" = "$wanted_name" ] &&
      [ "$installed_tag" = "$wanted_tag" ]; then
      return 0
    fi
  done <<< "$INSTALLED_MODELS"
  return 1
}

pull_model() {
  local model="$1"
  if model_installed "$model"; then
    log "$model zaten kurulu, indirme atlandı"
  else
    log "$model indiriliyor…"
    ollama pull "$model"
  fi
}

if ! curl -fsS --max-time 3 "$OLLAMA_URL/api/tags" >/dev/null 2>&1; then
  warn "Ollama servisi kapalı görünüyor ($OLLAMA_URL). macOS'ta: 'open -a Ollama' veya 'ollama serve'"
  warn "Servis açıldıktan sonra: ollama pull $EMBED_MODEL && ollama pull $MODEL"
else
  log "Ollama çalışıyor. Modeller kontrol ediliyor…"
  INSTALLED_MODELS="$(ollama list 2>/dev/null | awk 'NR > 1 { print $1 }')"
  pull_model "$EMBED_MODEL"
  pull_model "$MODEL"
fi

# ---------------------------------------------------------------- 5) PDF fontu
FONT_DIR="$BACKEND_DIR/app/assets/fonts"
mkdir -p "$FONT_DIR"
if [ ! -f "$FONT_DIR/DejaVuSans.ttf" ]; then
  FONT_URL="https://raw.githubusercontent.com/dejavu-fonts/dejavu-fonts/master/ttf/DejaVuSans.ttf"
  if curl -fsSL --max-time 60 "$FONT_URL" -o "$FONT_DIR/DejaVuSans.ttf" 2>/dev/null; then
    log "PDF dışa aktarma fontu indirildi (DejaVuSans.ttf)"
  else
    warn "Font indirilemedi. PDF'te Türkçe karakterler için APP_EXPORT_FONT_PATH ayarlayın."
  fi
fi

mkdir -p "$ROOT_DIR/data"

cat <<EOF

============================================================
 Kurulum tamam. Sonraki adımlar:

   1) Backend + Ollama'yı birlikte başlat:
        ./start_local.sh

   2) Tarayıcıda:  http://127.0.0.1:8000/docs
      Sağlık:      curl -s http://127.0.0.1:8000/health | python3 -m json.tool

   3) Flutter istemcisi (ayrı terminal):
        cd frontend && flutter run -d macos

   Testler:     cd backend && .venv/bin/pytest -q
   Ayrıntılar:  README.md
============================================================
EOF
