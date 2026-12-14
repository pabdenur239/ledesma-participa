#!/usr/bin/env bash
# Receptor de despliegues de Ledesma Participa en el VPS.
#
# Se instala UNA vez en el VPS y se ata a una clave SSH dedicada mediante
# `command="..."` en authorized_keys: esa clave solo puede ejecutar este
# script, nunca una consola. GitHub Actions le manda por la entrada estándar
# un .tar.gz con el código (motor_noticias/, config/, scripts/, *.py de la
# raíz y requirements.txt) y una de estas órdenes:
#
#   verificar <ref>   compara y muestra qué cambiaría. No toca nada.
#   desplegar <ref>   respalda lo que se va a pisar, copia, reinicia los
#                     servicios ledesma-* activos y, si alguno falla,
#                     vuelve atrás solo.
#   revertir          restaura el último respaldo y reinicia los servicios.
#
# Nunca toca docs/, data/, la base de datos, app/ ni archivos .env. Nunca
# borra archivos que ya existían.
set -euo pipefail
umask 022

APP="${LP_APP:-/opt/ledesma-participa}"
BASE="${LP_DEPLOY_BASE:-/opt/ledesma-deploy}"
RESPALDOS="$BASE/respaldos"
MAX_RESPALDOS=10
PERMITIDOS_RE='^(motor_noticias|config|scripts)/|^[A-Za-z0-9_]+\.py$|^requirements\.txt$'

orden="${SSH_ORIGINAL_COMMAND:-${*:-}}"
read -r accion ref _resto <<<"$orden" || true
ref="${ref:-sin-ref}"
if [[ ! "$ref" =~ ^[A-Za-z0-9._/-]{1,100}$ ]]; then
  echo "ERROR: ref inválida." >&2; exit 2
fi

mkdir -p "$RESPALDOS"
exec 9>"$BASE/.bloqueo"
flock -n 9 || { echo "ERROR: hay otro despliegue en curso." >&2; exit 3; }

servicios_activos() {
  systemctl list-units --type=service --state=active --no-legend --plain 'ledesma-*' \
    | awk '{print $1}' | grep -v -- '-tunnel\.service$' || true
}

servicios_en_falla() {
  systemctl list-units --type=service --state=failed --no-legend --plain 'ledesma-*' \
    | awk '{print $1}' | sort || true
}

# Reinicia los servicios ledesma-* que estaban corriendo y falla solo si
# aparece una falla NUEVA (uno que ya fallaba antes no cuenta). Los
# servicios que disparan los timers toman el código nuevo en su próxima
# corrida.
reiniciar_y_verificar() {
  local fallo=0 antes nuevos s
  antes="$(servicios_en_falla)"
  for s in $(servicios_activos); do
    echo "Reiniciando $s"
    systemctl restart "$s" || fallo=1
  done
  sleep 5
  nuevos="$(comm -13 <(echo "$antes") <(servicios_en_falla) | sed '/^$/d')"
  if [[ -n "$nuevos" ]]; then
    echo "Servicios que empezaron a fallar:"; echo "$nuevos"
    fallo=1
  fi
  return $fallo
}

restaurar() {
  local dir="$1" f
  echo "Restaurando respaldo $(basename "$dir")"
  if [[ -s "$dir/nuevos.txt" ]]; then
    while IFS= read -r f; do
      if [[ "$f" =~ $PERMITIDOS_RE && "$f" != *..* ]]; then rm -f -- "$APP/$f"; fi
    done <"$dir/nuevos.txt"
  fi
  if [[ -s "$dir/previos.tar.gz" ]]; then
    # tar conserva dueño y permisos originales al extraer como root.
    tar -xzpf "$dir/previos.tar.gz" -C "$APP"
  fi
  return 0
}

respaldos_vigentes() {
  local d
  for d in "$RESPALDOS"/*; do
    if [[ -d "$d" && "$(basename "$d")" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]; then echo "$d"; fi
  done | sort
}

if [[ "$accion" == "revertir" ]]; then
  ultimo="$(respaldos_vigentes | tail -1)"
  [[ -n "$ultimo" ]] || { echo "ERROR: no hay respaldos." >&2; exit 4; }
  restaurar "$ultimo"
  mv "$ultimo" "$ultimo.revertido"
  reiniciar_y_verificar && echo "OK: revertido." || { echo "ATENCIÓN: revertido, pero hay servicios en falla." >&2; exit 5; }
  exit 0
fi

if [[ "$accion" != "verificar" && "$accion" != "desplegar" ]]; then
  echo "ERROR: orden no reconocida. Usar: verificar <ref> | desplegar <ref> | revertir" >&2; exit 2
fi

stage="$(mktemp -d)"; trap 'rm -rf "$stage"' EXIT
cat >"$stage/paquete.tar.gz"
mkdir "$stage/nuevo"

# Validar el paquete antes de abrirlo: solo rutas permitidas, nada absoluto,
# nada con "..", nada de enlaces.
if tar -tzvf "$stage/paquete.tar.gz" | awk '{print substr($1,1,1)}' | grep -q '[lh]'; then
  echo "ERROR: el paquete trae enlaces." >&2; exit 6
fi
while IFS= read -r f; do
  [[ "$f" == */ ]] && continue
  if [[ "$f" == /* || "$f" == *..* || ! "$f" =~ $PERMITIDOS_RE ]]; then
    echo "ERROR: ruta no permitida en el paquete: $f" >&2; exit 6
  fi
done < <(tar -tzf "$stage/paquete.tar.gz")
tar -xzf "$stage/paquete.tar.gz" -C "$stage/nuevo" --no-same-owner --no-same-permissions

# Comprobaciones mínimas: Python compila y los JSON de config son válidos.
python3 -m compileall -q "$stage/nuevo" >/dev/null || { echo "ERROR: el código no compila." >&2; exit 7; }
for j in "$stage"/nuevo/config/*.json; do
  [[ -e "$j" ]] || continue
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$j" || { echo "ERROR: JSON inválido: ${j#$stage/nuevo/}" >&2; exit 7; }
done
find "$stage/nuevo" -name __pycache__ -type d -prune -exec rm -rf {} +

( cd "$stage/nuevo" && find . -type f | sed 's#^\./##' | sort ) >"$stage/lista.txt"
: >"$stage/modificados.txt"; : >"$stage/nuevos.txt"
while IFS= read -r f; do
  if [[ -e "$APP/$f" ]]; then
    cmp -s "$stage/nuevo/$f" "$APP/$f" || echo "$f" >>"$stage/modificados.txt"
  else
    echo "$f" >>"$stage/nuevos.txt"
  fi
done <"$stage/lista.txt"

echo "Ref: $ref"
echo "Archivos modificados: $(wc -l <"$stage/modificados.txt")"; sed 's/^/  M /' "$stage/modificados.txt"
echo "Archivos nuevos: $(wc -l <"$stage/nuevos.txt")"; sed 's/^/  + /' "$stage/nuevos.txt"

if [[ "$accion" == "verificar" ]]; then
  echo; echo "Diferencias (solo config/ y hasta 400 líneas):"
  while IFS= read -r f; do
    if [[ "$f" == config/* ]]; then diff -u "$APP/$f" "$stage/nuevo/$f" || true; fi
  done <"$stage/modificados.txt" | head -400
  echo; echo "Verificación terminada. No se cambió nada."
  exit 0
fi

if [[ ! -s "$stage/modificados.txt" && ! -s "$stage/nuevos.txt" ]]; then
  echo "Sin cambios: producción ya tiene este código."; exit 0
fi

marca="$(date -u +%Y%m%dT%H%M%SZ)"
dir="$RESPALDOS/$marca"; mkdir -p "$dir"
echo "$ref" >"$dir/ref.txt"
cp "$stage/nuevos.txt" "$dir/nuevos.txt"
if [[ -s "$stage/modificados.txt" ]]; then
  tar -czpf "$dir/previos.tar.gz" -C "$APP" -T "$stage/modificados.txt"
fi
echo "Respaldo guardado: $dir"

copiar() {
  local dueno f modo
  dueno="$(stat -c %u:%g "$APP")"
  while IFS= read -r f; do
    if [[ -e "$APP/$f" ]]; then modo="$(stat -c %a "$APP/$f")"; else modo=644; fi
    install -D -m "$modo" -o "${dueno%%:*}" -g "${dueno##*:}" "$stage/nuevo/$f" "$APP/$f" || return 1
  done < <(cat "$stage/modificados.txt" "$stage/nuevos.txt")
  return 0
}
if ! copiar; then
  echo "FALLÓ la copia: vuelvo atrás automáticamente." >&2
  restaurar "$dir"; mv "$dir" "$dir.revertido"; exit 9
fi
find "$APP/motor_noticias" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true

if reiniciar_y_verificar; then
  echo "OK: desplegado $ref."
else
  echo "FALLÓ el reinicio: vuelvo atrás automáticamente." >&2
  restaurar "$dir"; mv "$dir" "$dir.revertido"
  reiniciar_y_verificar || true
  exit 8
fi

# Conservar solo los últimos respaldos.
respaldos_vigentes | head -n -"$MAX_RESPALDOS" | while IFS= read -r d; do rm -rf -- "$d"; done
