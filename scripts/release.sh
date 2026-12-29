#!/usr/bin/env bash
#
# What a release is made of. .github/workflows/release.yml calls this, and so
# can a person: everything but `publish` is safe to run anywhere.
#
#   release.sh check   0.2.0              every file agrees on the version
#   release.sh build   0.2.0 [component]  build the images, all or one
#   release.sh publish 0.2.0 <directory>  push, sign, and attest what was built
#
# `publish` takes a directory of <component>.tar and <component>.cdx.json: the
# images that were scanned, not a second build that ought to be the same.
set -euo pipefail
cd "$(dirname "$0")/.."

REGISTRY="${REGISTRY:-ghcr.io/ultron13}"
SOURCE="https://github.com/ultron13/bonerepo"
COMPONENTS=(api web generator cli)

usage() { sed -n '3,11p' "$0" >&2; exit 2; }
image() { echo "$REGISTRY/plimsoll-$1:$2"; }

check() {
  local version="$1" failed=0
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Not a version: $version" >&2; exit 1; }
  says() {
    if [ "$2" = "$version" ]; then echo "  ok       $1"; else
      echo "  MISMATCH $1 says ${2:-nothing}"; failed=1
    fi
  }
  local chart=infrastructure/kubernetes/plimsoll
  says "$chart/Chart.yaml version" "$(sed -n 's/^version: *//p' $chart/Chart.yaml)"
  says "$chart/Chart.yaml appVersion" "$(sed -n 's/^appVersion: *"\(.*\)"/\1/p' $chart/Chart.yaml)"
  says "$chart/values.yaml image.tag" "$(sed -n 's/^  tag: *"\(.*\)"/\1/p' $chart/values.yaml)"
  says "apps/api/plimsoll_api/config.py" \
    "$(sed -n 's/^    version: str = "\(.*\)"/\1/p' apps/api/plimsoll_api/config.py)"
  # What each generator says it is when it registers.
  says "apps/agent/plimsoll_agent/channel.py" \
    "$(sed -n 's/^VERSION = "\(.*\)"/\1/p' apps/agent/plimsoll_agent/channel.py)"
  local file
  for file in apps/web/package.json packages/contracts/typescript/package.json; do
    says "$file" "$(sed -n 's/^  "version": "\(.*\)",/\1/p' "$file")"
  done
  # Twice at the top of the lock file: its own, and the root package's.
  says "apps/web/package-lock.json" \
    "$(sed -n '1,9s/^ *"version": "\(.*\)",/\1/p' apps/web/package-lock.json | sort -u)"
  # What people copy.
  says "examples/jenkins/Jenkinsfile" \
    "$(sed -n "s|.*plimsoll-cli:\([0-9.]*\)'.*|\1|p" examples/jenkins/Jenkinsfile)"
  for file in README.md docs/install.md; do
    says "$file" "$(sed -n 's/^git clone --branch v\([0-9.]*\) .*/\1/p' "$file")"
  done
  for file in $(git ls-files 'pyproject.toml' '*/pyproject.toml'); do
    says "$file" "$(sed -n 's/^version = "\(.*\)"/\1/p' "$file")"
  done
  return "$failed"
}

build() {
  local version="$1" revision component
  revision="$(git rev-parse HEAD)"
  shift
  for component in "$@"; do
    # One plain manifest, so that the digest that is scanned is the one that is
    # pushed. The bill of materials is attached, signed, when it is published.
    docker build --pull --provenance=false \
      -f "infrastructure/docker/$component.Dockerfile" \
      --build-arg GIT_SHA="$revision" \
      --label org.opencontainers.image.title="plimsoll-$component" \
      --label org.opencontainers.image.version="$version" \
      --label org.opencontainers.image.revision="$revision" \
      --label org.opencontainers.image.source="$SOURCE" \
      --label org.opencontainers.image.licenses=Apache-2.0 \
      -t "$(image "$component" "$version")" .
  done
}

# Whether the registry has this version. Anything but a clear yes or no stops
# the release: "could not tell" must not turn into "go ahead and overwrite".
published() {
  local answer
  if answer="$(docker pull -q "$1" 2>&1)"; then return 0; fi
  if grep -qiE 'manifest unknown|name unknown|not found|denied' <<< "$answer"; then return 1; fi
  echo "Cannot tell whether $1 exists: $answer" >&2
  exit 1
}

publish() {
  local version="$1" directory="$2" component ref built digest
  local -a sign verify digests=()
  if [ -n "${COSIGN_KEY:-}" ]; then
    # A rehearsal: a key made for it, and nothing written to the public log.
    sign=(--key "$COSIGN_KEY" --use-signing-config=false --tlog-upload=false --allow-http-registry)
    verify=(--key "${COSIGN_KEY%.key}.pub" --insecure-ignore-tlog --allow-http-registry)
  else
    # No key to keep or to lose. The certificate names this workflow, at this tag.
    sign=()
    verify=(--certificate-oidc-issuer https://token.actions.githubusercontent.com
      --certificate-identity "$SOURCE/.github/workflows/release.yml@refs/tags/v$version")
  fi

  # Every refusal comes before the first push, so a release is not left half done.
  for component in "${COMPONENTS[@]}"; do
    ref="$(image "$component" "$version")"
    [ -s "$directory/$component.cdx.json" ] || { echo "No bill of materials for $component" >&2; exit 1; }
    docker load -q -i "$directory/$component.tar" >/dev/null
    built="$(docker image inspect -f '{{.Id}}' "ghcr.io/ultron13/plimsoll-$component:$version")"
    docker tag "$built" "plimsoll-release-$component"
    if published "$ref" && [ "$(docker image inspect -f '{{.Id}}' "$ref")" != "$built" ]; then
      # Somebody may be running it. A version means one thing, for ever.
      echo "$ref is already published, and is not this build. Release a new version." >&2
      exit 1
    fi
  done

  for component in "${COMPONENTS[@]}"; do
    ref="$(image "$component" "$version")"
    docker tag "plimsoll-release-$component" "$ref"
    docker push -q "$ref" >/dev/null
    digest="$(docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$ref" \
      | grep -F "${ref%:*}@" | head -1)"
    [ -n "$digest" ] || { echo "$ref was pushed and has no digest" >&2; exit 1; }
    cosign sign --yes "${sign[@]}" "$digest"
    cosign attest --yes "${sign[@]}" --type cyclonedx \
      --predicate "$directory/$component.cdx.json" "$digest"
    cosign verify "${verify[@]}" "$digest" >/dev/null
    cosign verify-attestation "${verify[@]}" --type cyclonedx "$digest" >/dev/null
    digests+=("$digest")
  done

  printf '## Plimsoll %s\n\nPushed, signed, and verified:\n\n' "$version" >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
  # shellcheck disable=SC2016 # Markdown, not a command.
  printf -- '- `%s`\n' "${digests[@]}" >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
}

action="${1:-}"
version="${2:-}"
[ -n "$version" ] || usage
case "$action" in
  check) check "$version" ;;
  build) if [ -n "${3:-}" ]; then build "$version" "$3"; else build "$version" "${COMPONENTS[@]}"; fi ;;
  publish) [ -d "${3:-}" ] || usage; publish "$version" "$3" ;;
  *) usage ;;
esac
