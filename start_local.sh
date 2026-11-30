#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Tek komutluk yerel başlatıcı: Ollama + FastAPI backend
#
# 8 GB M1 Air için bellek disiplini:
#   OLLAMA_MAX_LOADED_MODELS=1  -> aynı anda tek model bellekte kalır
#   OLLAMA_KEEP_ALIVE=2m        -> iş bitince model 2 dakikada bırakılır
#
# Kullanım:
#   ./start_local.sh                     # 127.0.0.1:8000 (masaüstü)
#   APP_HOST=0.0.0.0 ./start_local.sh    # Codespaces / LAN
#   APP_OLLAMA_BASE_URL=http://... ./start_local.sh  # uzak/özel Ollama
#   PYTHON=... UVICORN=... ./start_local.sh
# Durdurma: Ctrl+C -> hem backend hem (bizim başlattığımız) Ollama kapanır.
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
PYTHON="${PYTHON:-$BACKEND_DIR/.venv/bin/python}"
UVICORN="${UVICORN:-$BACKEND_DIR/.venv/bin/uvicorn}"
HOST="${APP_HOST:-127.0.0.1}"
PORT="${APP_PORT:-8000}"
BASE_URL="http://${HOST}:${PORT}"
OLLAMA_URL="${OLLAMA_URL:-${APP_OLLAMA_BASE_URL:-http://127.0.0.1:11434}}"
OLLAMA_URL="${OLLAMA_URL%/}"
# Backend ve Ollama CLI aynı sunucuya konuşsun (özel port/konak verildiyse).
export APP_OLLAMA_BASE_URL="${APP_OLLAMA_BASE_URL:-$OLLAMA_URL}"
export OLLAMA_HOST="${OLLAMA_HOST:-$OLLAMA_URL}"

LOG_DIR="${TMPDIR:-/tmp}"
BACKEND_LOG="$LOG_DIR/ders-asistani-backend.log"
OLLAMA_LOG="$LOG_DIR/ders-asistani-ollama.log"

# 8 GB cihaz: tek model + kısa keep-alive (Ollama süreci bu değerleri okur).
export OLLAMA_MAX_LOADED_MODELS="${OLLAMA_MAX_LOADED_MODELS:-1}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-2m}"
export APP_LLM_KEEP_ALIVE="${APP_LLM_KEEP_ALIVE:-2m}"

BACKEND_PID=""
OLLAMA_PID=""

cleanup() {
  local status=$?
  trap - INT TERM EXIT
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo
    echo "⏹  Backend kapatılıyor (PID $BACKEND_PID)…"
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$OLLAMA_PID" ]] && kill -0 "$OLLAMA_PID" 2>/dev/null; then
    echo "⏹  Ollama kapatılıyor (PID $OLLAMA_PID)…"
    kill "$OLLAMA_PID" 2>/dev/null || true
    wait "$OLLAMA_PID" 2>/dev/null || true
  fi
  exit "$status"
}
trap cleanup INT TERM EXIT

# URL yanıt verene kadar bekler; süreç ölürse/timeout olursa 1 döner.
# 5. parametre günlük dosyasıdır: `set -u` altında global değişkene güvenmeden
# çağıran taraf hangi günlüğü göstereceğini açıkça verir.
wait_for() {
  local name="$1" url="$2" timeout="$3" pid="${4:-}" log_file="${5:-}" waited=0
  while :; do
    if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
      return 0
    fi
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      echo "… $name süreci kapandı (günlük: ${log_file:-yok})"
      return 1
    fi
    if ((waited >= timeout)); then
      echo "… $name $timeout sn içinde yanıt vermedi (günlük: ${log_file:-yok})"
      return 1
    fi
    sleep 1
    waited=$((waited + 1))
  done
}

print_health() {
  echo
  echo "🩺 Sağlık raporu: $BASE_URL/health"
  if command -v python3 >/dev/null 2>&1; then
    curl -fsS --max-time 20 "$BASE_URL/health" | python3 -c '
import json
import sys

data = json.load(sys.stdin)
models = data.get("models") or {}
status = data.get("status")
version = data.get("version")
offline_only = data.get("offline_only")
print(f"   durum: {status} · sürüm: {version} · offline_only: {offline_only}")
llm = models.get("llm")
embedding = models.get("embedding")
dim = models.get("embedding_dim")
ctx = models.get("num_ctx")
print(f"   modeller: {llm} + {embedding} ({dim}d, num_ctx={ctx})")
for item in data.get("components") or []:
    name = item.get("name")
    state = item.get("state")
    detail = item.get("detail")
    print(f"   - {name}: {state} ({detail})")
' || true
  else
    curl -fsS --max-time 20 "$BASE_URL/health" || true
    echo
  fi
}

# ---------------------------------------------------------------------------
# 0) Ön koşullar
# ---------------------------------------------------------------------------
if ! command -v curl >/dev/null 2>&1; then
  echo "HATA: curl bulunamadı; sağlık kontrolü için gerekli." >&2
  exit 1
fi
if [[ ! -x "$UVICORN" ]]; then
  cat >&2 <<EOF
HATA: backend sanal ortamı bulunamadı: $UVICORN
Önce kurulumu tamamlayın:
  chmod +x setup_offline.sh && ./setup_offline.sh
EOF
  exit 1
fi

# ---------------------------------------------------------------------------
# 1) Ollama (opsiyonel: yoksa backend yine de açılır, LLM uçları degraded)
# ---------------------------------------------------------------------------
if curl -fsS --max-time 2 "$OLLAMA_URL/api/tags" >/dev/null 2>&1; then
  echo "✔ Ollama zaten çalışıyor: $OLLAMA_URL"
elif command -v ollama >/dev/null 2>&1; then
  echo "▶ Ollama başlatılıyor (OLLAMA_MAX_LOADED_MODELS=$OLLAMA_MAX_LOADED_MODELS, OLLAMA_KEEP_ALIVE=$OLLAMA_KEEP_ALIVE)…"
  ollama serve >"$OLLAMA_LOG" 2>&1 &
  OLLAMA_PID=$!
  if wait_for "Ollama" "$OLLAMA_URL/api/tags" 30 "$OLLAMA_PID" "$OLLAMA_LOG"; then
    echo "✔ Ollama hazır (günlük: $OLLAMA_LOG)"
  else
    echo "⚠  Ollama başlatılamadı; backend çalışmaya devam edecek (günlük: $OLLAMA_LOG)."
    OLLAMA_PID=""
  fi
else
  echo "⚠  'ollama' komutu bulunamadı; backend yalnızca yerel önbellekle açılacak."
  echo "   Kurulum: brew install --cask ollama && ollama pull bge-m3 && ollama pull qwen2.5:3b"
fi

# ---------------------------------------------------------------------------
# 2) FastAPI backend
# ---------------------------------------------------------------------------
echo "▶ Backend başlatılıyor: $BASE_URL (günlük: $BACKEND_LOG)"
(
  cd "$BACKEND_DIR"
  exec "$UVICORN" app.main:app --host "$HOST" --port "$PORT"
) >"$BACKEND_LOG" 2>&1 &
BACKEND_PID=$!

if ! wait_for "Backend" "$BASE_URL/health/live" 90 "$BACKEND_PID" "$BACKEND_LOG"; then
  echo "HATA: Backend ayağa kalkmadı. Son günlük satırları:" >&2
  tail -n 40 "$BACKEND_LOG" >&2 || true
  exit 1
fi
echo "✔ Backend hazır: $BASE_URL/docs"

print_health

cat <<EOF

──────────────────────────────────────────────────────────────────────
 Hazır. Flutter istemcisi için (ayrı terminal):
   cd frontend && flutter run -d macos

 Durdurmak için: Ctrl+C  (Ollama dahil temiz kapanır)
──────────────────────────────────────────────────────────────────────
EOF

# Backend kapanana kadar bekle; Ctrl+C trap'i ikisini de kapatır.
wait "$BACKEND_PID"
BACKEND_PID=""
