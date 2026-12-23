# Releasing

A release is three images, for linux/amd64, at
`ghcr.io/ultron13/plimsoll-{api,web,generator}:<version>`. The worker is the
`api` image with another command.

**No release has been made yet.**

## Making one

1. Set the version everywhere and check that every file agrees:
   `./scripts/release.sh check 0.2.0`.
2. Merge that, and wait for `main` to go green. A tag on a commit whose checks
   have not passed is refused.
3. `git tag v0.2.0 && git push origin v0.2.0`.

[`release.yml`](../.github/workflows/release.yml) then builds, scans, pushes,
signs, attaches a bill of materials, and verifies its own signatures. All three
images must scan clean before any is pushed.

A version is never replaced. If a release stops half way, re-run its failed jobs;
if it is wrong, release the next one.

## Before the first

- **Decide who approves.** In Settings → Environments, create `release` and add a
  required reviewer. Without one, pushing a tag publishes with nobody asked.
- **Decide who may tag.** A ruleset on `v*` tags stops anyone else creating or
  moving one.
- **Decide who may download.** The packages are private until each one's own
  settings make it public, and making one public cannot be undone. While they
  are private a cluster needs an image pull secret, which the chart does not yet
  take.

## Checking an image

```bash
cosign verify ghcr.io/ultron13/plimsoll-api:0.2.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/ultron13/bonerepo/.github/workflows/release.yml@refs/tags/v0.2.0
```

The same with `verify-attestation --type cyclonedx` returns the bill of
materials.

## What the rehearsal does not cover

A pull request that touches the release rehearses it against a temporary
registry with a throwaway key. Signing in to GitHub's registry and signing by the
workflow's own identity can only happen in a real release.
