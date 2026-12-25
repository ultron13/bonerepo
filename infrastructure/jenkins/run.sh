#!/usr/bin/env bash
#
# Try the example pipelines on a Jenkins of your own, beside `make dev`.
#
#   run.sh up     start it, with a test and a key made for it
#   run.sh test   and prove that both pipelines do what they say
#   run.sh down   remove it, and what it built
set -euo pipefail
cd "$(dirname "$0")/../.."

export PLIMSOLL_JENKINS_HOME="${PLIMSOLL_JENKINS_HOME:-/tmp/plimsoll-jenkins}"
COMPOSE=(docker compose -f infrastructure/docker/docker-compose.yml -f infrastructure/jenkins/docker-compose.yml)

up() {
  # Not --pull: this is built here, and the example names the published one.
  docker build -q -f infrastructure/docker/cli.Dockerfile -t plimsoll-cli:trial . >/dev/null
  mkdir -p "$PLIMSOLL_JENKINS_HOME"
  # Jenkins is user 1000 in its image, whoever you are here.
  chmod 777 "$PLIMSOLL_JENKINS_HOME"
  PLIMSOLL_API_KEY="$(uv run python infrastructure/jenkins/trial.py prepare)"
  JENKINS_ADMIN_PASSWORD="${JENKINS_ADMIN_PASSWORD:-$(openssl rand -hex 12)}"
  TARGET_API_TOKEN="$(openssl rand -hex 12)"
  export PLIMSOLL_API_KEY JENKINS_ADMIN_PASSWORD TARGET_API_TOKEN
  "${COMPOSE[@]}" up -d --build jenkins
  echo "Jenkins is starting at http://localhost:8090. Sign in as admin / $JENKINS_ADMIN_PASSWORD"
}

down() {
  # What Compose would refuse to do without them.
  export PLIMSOLL_API_KEY=x JENKINS_ADMIN_PASSWORD=x TARGET_API_TOKEN=x
  "${COMPOSE[@]}" rm -sf jenkins
  # Its files belong to its own user.
  docker run --rm -u 0 -v "$PLIMSOLL_JENKINS_HOME:/old" plimsoll-cli:trial \
    find /old -mindepth 1 -delete
  rmdir "$PLIMSOLL_JENKINS_HOME"
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  test)
    up
    JENKINS_ADMIN_PASSWORD="$JENKINS_ADMIN_PASSWORD" uv run python infrastructure/jenkins/trial.py prove
    ;;
  *) sed -n '3,8p' "$0" >&2; exit 2 ;;
esac
