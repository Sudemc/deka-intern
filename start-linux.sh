#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
export PORT="${PORT:-8090}"

if command -v python3 >/dev/null 2>&1; then
  PY_CMD="python3"
elif command -v python >/dev/null 2>&1; then
  PY_CMD="python"
else
  echo "Python 3 bulunamadi."
  exit 1
fi

if ! "${PY_CMD}" -c "import reportlab; from PIL import Image" >/dev/null 2>&1; then
  echo "PDF rapor bileşenleri kuruluyor..."
  "${PY_CMD}" -m pip install -r requirements.txt
fi

# Optional JSON performance accelerator. Failure is non-fatal; server has stdlib fallback.
if ! "${PY_CMD}" -c "import orjson" >/dev/null 2>&1; then
  echo "Gerber performans hızlandırıcısı kuruluyor..."
  if ! "${PY_CMD}" -m pip install "orjson>=3.10,<4" >/dev/null 2>&1; then
    echo "Uyarı: orjson kurulamadı; standart JSON motoru ile devam ediliyor."
  fi
fi

PORT="$("${PY_CMD}" - <<'PY'
import socket
for port in range(8090, 8100):
    sock = socket.socket()
    try:
        if sock.connect_ex(("127.0.0.1", port)) != 0:
            print(port)
            break
    finally:
        sock.close()
else:
    raise SystemExit(1)
PY
)" || {
  echo "8090-8099 arasinda bos port bulunamadi."
  exit 1
}
export PORT

echo "Ardenix Gerber Viewer is starting at http://127.0.0.1:${PORT}"
if command -v xdg-open >/dev/null 2>&1; then
  xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
elif command -v open >/dev/null 2>&1; then
  open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
fi

"${PY_CMD}" server.py
