#!/usr/bin/env bash
#
# The install as somebody new does it, on this machine: then a load test through the
# front door, a second install over the first, and a backup brought back. Then from the last
# release to these files and back again, as docs/install.md says.
#
# Needs docker, uv and the internet: the last release is downloaded. It uses the ports 8443 and 8088, and removes what it made. It
# refuses to begin where an install is, because that is the end of it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

if docker volume inspect plimsoll-server_database >/dev/null 2>&1; then
  echo "This machine has an install already, and this test ends by removing it." >&2; exit 1
fi
WORK="$(mktemp -d)"
export PLIMSOLL_SERVER_DIR="$WORK/server"
SERVER=infrastructure/single-server/server.sh
finish() {
  status=$?
  if [ "$status" -ne 0 ]; then
    "$SERVER" compose ps -a || true
    "$SERVER" compose logs --tail 80 || true
  fi
  docker rm -f plimsoll-try-git plimsoll-try-shop >/dev/null 2>&1 || true
  "$SERVER" compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap finish EXIT
refused() { if "$@" >"$WORK/said" 2>&1; then echo "Accepted: $*" >&2; exit 1; fi; }

echo "== What it does not begin with"
refused "$SERVER" install --host plimsoll.example.com
refused "$SERVER" install --host 'a b' --admin admin@example.com
refused "$SERVER" install --host 192.0.2.7 --admin admin@example.com
refused "$SERVER" status
[ ! -e "$PLIMSOLL_SERVER_DIR" ]

echo "== Install"
install() {
  "$SERVER" install --host localhost --tls internal --port 8443 --http-port 8088 --build \
    --admin admin@example.com --organisation "Acme & Sons"
}
install | tee "$WORK/install"
PASSWORD="$(sed -n 's/^  Password  *//p' "$WORK/install")"
export PASSWORD
[ -n "$PASSWORD" ]

echo "== What it keeps, and what it shows"
[ "$(stat -c %a "$PLIMSOLL_SERVER_DIR/settings.env")" = 600 ]
# One of them is meant to be reached, and nothing has a password that everybody knows.
published="$("$SERVER" compose ps --format '{{.Service}} {{.Ports}}' | grep -- '->' | cut -d' ' -f1)"
[ "$published" = proxy ]
if grep -qE '_dev|development' "$PLIMSOLL_SERVER_DIR/settings.env"; then exit 1; fi
"$SERVER" compose cp proxy:/data/caddy/pki/authorities/local/root.crt "$WORK/root.crt"

echo "== A load test"
# A Git server and a shop of its own to test, as a team would have them on its network.
for one in script-fixture demo-target; do
  docker build -q -f "infrastructure/docker/$one.Dockerfile" -t "plimsoll-try-$one" . >/dev/null
done
beside() { # name of the container, image, name on the network
  docker run -d --name "$1" --network plimsoll-server_generators --network-alias "$3" "$2" >/dev/null
  docker network connect --alias "$3" plimsoll-server_default "$1"
}
neighbours() {
  beside plimsoll-try-git plimsoll-try-script-fixture git.lan
  beside plimsoll-try-shop plimsoll-try-demo-target demo-target
  # Both take a while to be there, and the first thing the journey does is to read a plan.
  answers plimsoll-try-git git ls-remote --exit-code http://git.lan/public/plans.git main
  answers plimsoll-try-shop python -c \
    'import urllib.request; urllib.request.urlopen("http://demo-target:8080/healthz", timeout=5)'
}
answers() { # name of the container, and what is asked from inside it
  for _ in $(seq 60); do
    if docker exec "$@" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "$1 did not answer within a minute." >&2
  docker logs --tail 40 "$1" >&2
  return 1
}
neighbours
echo "PLIMSOLL_GIT_ALLOWED_HOSTS=git.lan" >> "$PLIMSOLL_SERVER_DIR/extra.env"
"$SERVER" start
CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py run https://localhost:8443

echo "== A backup"
"$SERVER" backup "$WORK/backup"
[ -s "$WORK/backup/plimsoll.dump" ] && [ -n "$(find "$WORK/backup/objects" -type f | head -1)" ]
# A disk that is too small is found out before anything is written.
mkdir "$WORK/small"
if sudo -n mount -t tmpfs -o "size=1m,uid=$(id -u)" tmpfs "$WORK/small"; then
  refused "$SERVER" backup "$WORK/small/backup"
  [ ! -e "$WORK/small/backup" ]
  sudo -n umount "$WORK/small"
else
  echo "Not tried: a small disk needs sudo."
fi

echo "== Installed again, over it"
before="$(grep -E 'PASSWORD|SECRET|KEY|TOKEN' "$PLIMSOLL_SERVER_DIR/settings.env" | sort | sha256sum)"
install > "$WORK/again"
grep -q "there already" "$WORK/again"
[ "$before" = "$(grep -E 'PASSWORD|SECRET|KEY|TOKEN' "$PLIMSOLL_SERVER_DIR/settings.env" | sort | sha256sum)" ]
grep -q git.lan "$PLIMSOLL_SERVER_DIR/extra.env"
CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py look https://localhost:8443

echo "== The data lost, and brought back"
docker rm -f plimsoll-try-git plimsoll-try-shop >/dev/null
"$SERVER" compose down -v
"$SERVER" start
neighbours
refused env CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py look https://localhost:8443
# Its certificate was lost with the rest.
"$SERVER" compose cp proxy:/data/caddy/pki/authorities/local/root.crt "$WORK/root.crt"
# One that has no room for it says so, changes nothing, and lets people in again.
cp -r "$WORK/backup" "$WORK/huge"
sed -i 's/^database_bytes=.*/database_bytes=999999999999999/' "$WORK/huge/MANIFEST"
refused "$SERVER" restore "$WORK/huge"
[ "$("$SERVER" compose ps proxy --format '{{.State}}')" = running ]
"$SERVER" restore "$WORK/backup"
CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py look https://localhost:8443

echo "== The only password forgotten"
look() { CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py look https://localhost:8443; }
refused "$SERVER" new-password nobody@example.com
forgotten="$PASSWORD"
PASSWORD="$("$SERVER" new-password admin@example.com | sed -n 's/^  Password  *//p')"
[ -n "$PASSWORD" ]
refused env PASSWORD="$forgotten" CA="$WORK/root.crt" \
  uv run python infrastructure/single-server/journey.py look https://localhost:8443
# Nothing opens with it but choosing another.
refused look
NEW_PASSWORD="chosen by whoever runs this" look
PASSWORD="chosen by whoever runs this" look

echo "== The last release"
docker rm -f plimsoll-try-git plimsoll-try-shop >/dev/null
"$SERVER" compose down -v
rm -rf "$PLIMSOLL_SERVER_DIR"
HERE="https://github.com/ultron13/bonerepo.git"
last="$(git ls-remote --tags --refs "$HERE" 'v*' | sed 's#.*/##' | sort -V | tail -1)"
git -c advice.detachedHead=false clone -q --depth 1 --branch "$last" "$HERE" "$WORK/last"
LAST="$WORK/last/$SERVER"
"$LAST" install --host localhost --tls internal --port 8443 --http-port 8088 \
  --admin admin@example.com | tee "$WORK/install"
PASSWORD="$(sed -n 's/^  Password  *//p' "$WORK/install")"
echo "PLIMSOLL_GIT_ALLOWED_HOSTS=git.lan" >> "$PLIMSOLL_SERVER_DIR/extra.env"
"$LAST" start
neighbours
"$LAST" compose cp proxy:/data/caddy/pki/authorities/local/root.crt "$WORK/root.crt"
CA="$WORK/root.crt" uv run python "$WORK/last/infrastructure/single-server/journey.py" run https://localhost:8443

echo "== Upgraded from $last to these files"
# What these files make cannot be downloaded yet, and what the release has can.
images_from() { # 1 to build them, and the registry in their names
  sed -i "s#^PLIMSOLL_SERVER_BUILD=.*#PLIMSOLL_SERVER_BUILD=$1#; s#^PLIMSOLL_SERVER_REGISTRY=.*#PLIMSOLL_SERVER_REGISTRY=$2#" \
    "$PLIMSOLL_SERVER_DIR/settings.env"
}
images_from 1 plimsoll-local
"$SERVER" upgrade
CA="$WORK/root.crt" uv run python infrastructure/single-server/journey.py look https://localhost:8443

echo "== And back to $last"
docker rm -f plimsoll-try-git plimsoll-try-shop >/dev/null
"$SERVER" compose down
docker volume rm plimsoll-server_database plimsoll-server_queue
images_from 0 ghcr.io/ultron13
"$LAST" upgrade --no-backup
neighbours
"$LAST" restore "$PLIMSOLL_SERVER_DIR"/backups/before-*
CA="$WORK/root.crt" uv run python "$WORK/last/infrastructure/single-server/journey.py" look https://localhost:8443

echo "It installs, runs a load test, keeps its secrets, comes back from a backup, and goes"
echo "from $last to these files and back."
