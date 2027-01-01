#!/usr/bin/env bash
#
# Plimsoll on one machine, for real use. It needs Docker and nothing else.
#
#   server.sh install --host plimsoll.example.com --admin you@example.com
#   server.sh upgrade              to the version of these files, after a backup
#   server.sh status | start | stop
#   server.sh backup [directory]
#   server.sh restore <directory>
#   server.sh new-password <email> [--administrator]
#                                  for somebody who cannot sign in, and nobody inside can help
#                                  (--organisation NAME too, if the address is in several)
#   server.sh compose ...          anything docker compose can do with it
#
# Of install:
#   --host NAME          the name or address that people type
#   --admin ADDRESS      the email address of the first administrator
#   --organisation NAME  what the first organisation is called
#   --tls internal       a certificate of its own, for a server the internet cannot reach
#   --cert F --key F     a certificate that you have
#   --port N             another port than 443
#   --http-port N        another port than 80, which only sends people on to https
#   --build              make the images from these files, and do not download them
#
# What it makes is kept in $PLIMSOLL_SERVER_DIR, or ~/plimsoll-server. Keep a copy of that
# directory somewhere else: without the key in it, stored secrets cannot be read again.
set -euo pipefail
# What this writes holds every password there is.
umask 077

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
DIR="${PLIMSOLL_SERVER_DIR:-$HOME/plimsoll-server}"
SETTINGS="$DIR/settings.env"
GENERATOR=plimsoll-server/generator:current

usage() { sed -n '3,26p' "${BASH_SOURCE[0]}" | sed 's/^#//; s/^ //'; }
say() { printf '%s\n' "$*"; }
stop() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }

compose() { docker compose --env-file "$SETTINGS" -f "$HERE/docker-compose.yml" "$@"; }
setting() { sed -n "s/^PLIMSOLL_SERVER_$1=//p" "$SETTINGS"; }
# In place, so that a line somebody added stays.
set_to() {
  local other
  other="$(grep -v "^PLIMSOLL_SERVER_$1=" "$SETTINGS" || true)"
  printf '%s\nPLIMSOLL_SERVER_%s=%s\n' "$other" "$1" "$2" > "$SETTINGS.new"
  mv "$SETTINGS.new" "$SETTINGS"
}
installed() { [ -f "$SETTINGS" ] || stop "nothing is installed in $DIR. Begin with: $0 install"; }

hex() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }
# 32 bytes in the alphabet of URLs, which is what the application asks of its key.
key() { head -c 32 /dev/urandom | base64 | tr -d '\n' | tr '+/' '-_'; }

version_here() { sed -n 's/^    version: str = "\(.*\)"/\1/p' "$ROOT/apps/api/plimsoll_api/config.py"; }

needs() {
  command -v docker >/dev/null || stop "Docker is not installed. https://docs.docker.com/engine/install/"
  docker info >/dev/null 2>&1 || stop "Docker does not answer. Is it running, and may you use it?"
  local found
  found="$(docker compose version --short 2>/dev/null || true)"
  found="${found#v}"
  [ "$(printf '%s\n2.24.0\n' "${found:-0}" | sort -V | head -1)" = 2.24.0 ] \
    || stop "Docker Compose 2.24 or later is needed, and this is ${found:-none}."
  [ -S /var/run/docker.sock ] || stop "/var/run/docker.sock is not there. Rootless Docker is not supported."
}

images() {
  local registry version
  # Whoever owns the socket now: an update of Docker can change it.
  set_to DOCKER_GID "$(stat -c %g /var/run/docker.sock)"
  registry="$(setting REGISTRY)" version="$(setting VERSION)"
  if [ "$(setting BUILD)" = 1 ]; then
    say "Building $version from these files. The first time takes some minutes."
    local component
    for component in api web generator; do
      REGISTRY="$registry" "$ROOT/scripts/release.sh" build "$version" "$component"
    done
    compose pull -q --ignore-buildable proxy postgres redis objectstore
  else
    case "$(uname -m)" in x86_64 | amd64) ;; *)
      stop "the images are for x86-64, and this is $(uname -m). Use --build." ;;
    esac
    say "Downloading $version."
    compose --profile images pull -q
  fi
  docker tag "$registry/plimsoll-generator:$version" "$GENERATOR"
}

ready() {
  local _
  for _ in $(seq 60); do
    [ "$(compose ps proxy --format '{{.State}}')" = running ] \
      && compose exec -T worker python -c \
        "import urllib.request as u; u.urlopen('http://127.0.0.1:9100/healthz', timeout=4)" </dev/null 2>/dev/null \
      && return 0
    sleep 3
  done
  compose ps -a
  stop "it did not come up. See why with: $0 compose logs"
}

up() {
  set_to DOCKER_GID "$(stat -c %g /var/run/docker.sock)"
  compose up -d --remove-orphans --quiet-pull || {
    compose logs --tail 40 migrate api >&2 || true
    stop "it did not start."
  }
  ready
}

install_it() {
  local host="" admin="" organisation="Plimsoll" tls="" cert="" private="" port=443 http=80 build=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --host) host="${2:-}"; shift 2 ;;
      --admin) admin="${2:-}"; shift 2 ;;
      --organisation) organisation="${2:-}"; shift 2 ;;
      --tls) tls="${2:-}"; shift 2 ;;
      --cert) cert="${2:-}"; shift 2 ;;
      --key) private="${2:-}"; shift 2 ;;
      --port) port="${2:-}"; shift 2 ;;
      --http-port) http="${2:-}"; shift 2 ;;
      --build) build=1; shift ;;
      *) usage >&2; stop "there is no option $1" ;;
    esac
  done
  [[ "$host" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] \
    || stop "--host is a name or an IPv4 address, as people will type it."
  [[ "$admin" =~ ^[^[:space:]@]+@[^[:space:]@]+$ ]] || stop "--admin is an email address."
  [[ "$port" =~ ^[0-9]+$ && "$http" =~ ^[0-9]+$ ]] || stop "a port is a number."
  [ -n "$organisation" ] || stop "--organisation is empty."
  case "$tls" in "" | internal) ;; *) stop "--tls is internal, or left out." ;; esac
  if [ -n "$cert$private" ]; then
    [ -f "$cert" ] && [ -f "$private" ] || stop "--cert and --key are two files, and both are needed."
    tls="/certs/cert.pem /certs/key.pem"
  elif [ -z "$tls" ] && { [ "$port" != 443 ] || [ "$http" != 80 ] || [[ "$host" =~ ^[0-9.]+$|^localhost$ ]]; }; then
    stop "a public certificate needs a public name, and ports 80 and 443. Use --tls internal, or --cert and --key."
  fi
  needs

  [[ "$DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || stop "the directory $DIR has a character that is not taken."
  mkdir -p "$DIR/certs"
  if [ -f "$SETTINGS" ]; then
    say "Found the settings in $DIR. The passwords and the data stay as they are."
  else
    if docker volume inspect plimsoll-server_database >/dev/null 2>&1; then
      stop "there is a database of an earlier install, and its passwords are not in $DIR. Put that
directory back, or remove the data for good with: docker volume rm plimsoll-server_database"
    fi
    {
      echo "# Made by server.sh. Keep a copy of this directory somewhere else."
      for name in ADMIN_PASSWORD OWNER_PASSWORD APP_PASSWORD S3_SECRET INSTANCE_TOKEN; do
        echo "PLIMSOLL_SERVER_$name=$(hex 24)"
      done
      echo "PLIMSOLL_SERVER_JWT_SECRET=$(hex 48)"
      echo "PLIMSOLL_SERVER_CREDENTIAL_KEY=$(key)"
    } > "$SETTINGS"
  fi
  [ -f "$DIR/extra.env" ] || cat > "$DIR/extra.env" <<'EXTRA'
# Settings of your own, one on each line. Apply them with: server.sh start
# docs/operations.md in the repository has them all. The usual ones:
#
# PLIMSOLL_SMTP_HOST=mail.example.com
# PLIMSOLL_SMTP_USER=...
# PLIMSOLL_SMTP_PASSWORD=...
# PLIMSOLL_SMTP_FROM=Plimsoll <plimsoll@example.com>
# PLIMSOLL_GIT_ALLOWED_HOSTS=git.example.lan
EXTRA
  if [ -n "$cert" ]; then
    cp "$cert" "$DIR/certs/cert.pem"
    cp "$private" "$DIR/certs/key.pem"
  fi

  local url="https://$host"
  [ "$port" = 443 ] || url="$url:$port"
  set_to DIR "$DIR"
  set_to HOST "$host"
  set_to URL "$url"
  # With its word, or nothing, which is a certificate from Let's Encrypt.
  set_to TLS "${tls:+tls $tls}"
  set_to HTTPS_PORT "$port"
  set_to HTTP_PORT "$http"
  set_to BUILD "$build"
  set_to REGISTRY "$([ "$build" = 1 ] && echo plimsoll-local || echo ghcr.io/ultron13)"
  set_to VERSION "$(version_here)"
  images
  up

  # A generator has two processors and two gigabytes. What the rest needs is left alone.
  local cpus memory generators first
  cpus="$(nproc)"
  memory="$(($(sed -n 's/^MemTotal: *\([0-9]*\).*/\1/p' /proc/meminfo) / 1048576))"
  generators="$(((cpus - 1) / 2 < (memory - 3) / 2 ? (cpus - 1) / 2 : (memory - 3) / 2))"
  [ "$generators" -ge 1 ] || generators=1
  say ""
  say "Plimsoll $(setting VERSION) is at $url"
  first="$(compose exec -T -e ORGANISATION="$organisation" -e ADMIN_EMAIL="$admin" \
    -e GENERATOR_IMAGE="$GENERATOR" -e GENERATORS="$generators" \
    -e GENERATOR_CPUS="$((cpus < 2 ? cpus : 2))" \
    api python - < "$HERE/first-organisation.py")" \
    || { say "$first"; stop "the first organisation could not be made, or not all of it."; }
  say "$first"
  say ""
  case "$first" in *Password*) say "The password is shown this once." ;; esac
  say "Its settings are in $DIR: keep a copy of that directory elsewhere."
  if [ "$tls" = internal ]; then
    say "Browsers warn about the certificate until they trust the one that made it. To get that:"
    say "  $0 compose cp proxy:/data/caddy/pki/authorities/local/root.crt ."
  fi
  if [ "$memory" -lt 7 ] || [ "$cpus" -lt 4 ]; then
    say "This machine has $cpus processors and $memory GB. Its own load can slow its results;"
    say "four processors and eight gigabytes are a better beginning."
  fi
}

backup() {
  installed
  local to="${1:-$DIR/backups/$(date -u +%Y%m%dT%H%M%SZ)}"
  # Each says so itself: `set -e` is off in here for whoever asks whether it worked.
  mkdir -p "$to" || return 1
  to="$(cd "$to" && pwd)" || return 1
  (cd "$ROOT" && COMPOSE="docker compose --env-file $SETTINGS -f $HERE/docker-compose.yml" \
    ./scripts/backup.sh "$to") || return 1
  say "That key is in $SETTINGS."
}

case "${1:-}" in
  install) shift; install_it "$@" ;;
  upgrade)
    installed; needs
    # Nothing goes back from a new schema but this.
    [ "${2:-}" = --no-backup ] || backup "$DIR/backups/before-$(version_here)-$(date -u +%Y%m%dT%H%M%SZ)" \
      || stop "nothing was upgraded. With a backup of your own elsewhere, made with '$0 backup
<directory>', use: $0 upgrade --no-backup"
    set_to VERSION "$(version_here)"
    images
    up
    say "Plimsoll $(setting VERSION) is at $(setting URL)"
    kept=("$DIR"/backups/before-*)
    # Never removed here: what somebody still needs, only they know.
    [ "${#kept[@]}" -lt 3 ] || say "There are ${#kept[@]} backups from before an upgrade, of \
$(du -shc "${kept[@]}" | tail -1 | cut -f1) in all, in $DIR/backups. One or two are enough: remove the oldest."
    ;;
  start) installed; needs; up; say "It is at $(setting URL)" ;;
  stop) installed; compose stop ;;
  status) installed; say "Plimsoll $(setting VERSION) at $(setting URL), settings in $DIR"; compose ps ;;
  backup) backup "${2:-}" ;;
  restore)
    installed
    from="$(cd "${2:?which directory?}" && pwd)"
    # Nobody may write to what is being replaced.
    compose stop proxy worker
    (cd "$ROOT" && COMPOSE="docker compose --env-file $SETTINGS -f $HERE/docker-compose.yml" \
      ./scripts/restore.sh "$from") || {
      # Half of it is no state to let anybody in to. Nothing at all is as it was before.
      [ $? -eq 3 ] || stop "the restore broke off. Nobody can sign in until one succeeds."
      up
      stop "nothing was restored, and it runs as it did."
    }
    # And it may be of an older version.
    up
    ;;
  new-password)
    installed
    who="${2:?whose email address?}"
    shift 2
    compose exec -T api python -m plimsoll_api.new_password --email "$who" "$@" </dev/null
    ;;
  compose) installed; shift; compose "$@" ;;
  -h | --help | help) usage ;;
  *) usage >&2; exit 2 ;;
esac
