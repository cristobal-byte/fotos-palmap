#!/usr/bin/env bash
# =============================================
#  fotos.palmap — iniciar todo
#  Uso:  bash iniciar.sh
# =============================================
DIR="$(cd "$(dirname "$0")" && pwd)"
CFG="$DIR/config.json"
PUERTO=$(python3 -c "import json;print(json.load(open('$CFG'))['puerto'])" 2>/dev/null || echo 8080)

echo ""
echo "╔══════════════════════════════════════════════╗"
echo "║          fotos.palmap  — iniciando           ║"
echo "╚══════════════════════════════════════════════╝"

# Matar instancias anteriores
OLD=$(lsof -ti tcp:$PUERTO 2>/dev/null)
[ -n "$OLD" ] && kill $OLD 2>/dev/null && sleep 0.4
pkill -f ngrok 2>/dev/null; sleep 0.3

# Servidor Python
python3 "$DIR/server.py" $PUERTO > "$DIR/server.log" 2>&1 &
SRV=$!
sleep 1
kill -0 $SRV 2>/dev/null || { echo "  ❌ Servidor no pudo iniciar. Revisa server.log"; exit 1; }
echo "  ✅ Servidor corriendo en puerto $PUERTO"

# Túnel ngrok
echo "  🌐 Iniciando túnel ngrok..."
nohup ngrok http $PUERTO --log=stdout > "$DIR/ngrok.log" 2>&1 &
NGR=$!
sleep 6

URL=$(curl -s http://localhost:4040/api/tunnels 2>/dev/null \
  | python3 -c "
import sys,json
try:
  d=json.load(sys.stdin)
  for t in d.get('tunnels',[]):
    if t.get('proto')=='https':
      print(t['public_url']); break
except: pass
" 2>/dev/null)

echo ""
echo "╔══════════════════════════════════════════════╗"
if [ -n "$URL" ]; then
  echo "║  ✅  Túnel activo                            ║"
  echo "╠══════════════════════════════════════════════╣"
  echo "║                                              ║"
  printf "║  📢  Galería pública (para tu IG):           ║\n"
  printf "║  %-44s║\n" "  $URL"
  echo "║                                              ║"
  printf "║  🔐  Tu panel admin (solo vos):              ║\n"
  printf "║  %-44s║\n" "  $URL/admin"
  echo "║                                              ║"
  echo "║  Contraseña: palmap2026                      ║"
  echo "║  (cámbiala en config.json)                   ║"
else
  echo "║  ⚠️  Túnel no disponible. Revisa ngrok.log   ║"
  echo "║  Local: http://localhost:$PUERTO             ║"
fi
echo "╠══════════════════════════════════════════════╣"
echo "║  Para detener todo: Ctrl+C                   ║"
echo "╚══════════════════════════════════════════════╝"
echo ""

trap "echo 'Deteniendo...'; kill $SRV $NGR 2>/dev/null; exit 0" INT TERM
wait
