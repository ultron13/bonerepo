#!/usr/bin/env bash
#
# Look for secrets in every commit there is. Nothing found is printed whole.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=8.30.1
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) build=linux_x64 sum=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;;
  *) echo "No checksum is kept for this machine. Install gitleaks $VERSION and run: gitleaks git --redact ." >&2; exit 2 ;;
esac

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
curl -fsSL -o "$WORK/gitleaks.tgz" \
  "https://github.com/gitleaks/gitleaks/releases/download/v$VERSION/gitleaks_${VERSION}_$build.tar.gz"
echo "$sum  $WORK/gitleaks.tgz" | sha256sum -c - >/dev/null
tar -xzf "$WORK/gitleaks.tgz" -C "$WORK" gitleaks
"$WORK/gitleaks" git --no-banner --redact -v .
