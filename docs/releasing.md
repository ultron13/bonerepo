# Releasing

A release is four images, for linux/amd64, at
`ghcr.io/ultron13/plimsoll-{api,web,generator,cli}:<version>`. The worker is the
`api` image with another command. `cli` is for pipelines, and came with 0.1.3.

Releases are listed
[on GitHub](https://github.com/ultron13/bonerepo/releases), starting with 0.1.0.
Anyone can download the images.

## Making one

1. Set the version everywhere and check that every file agrees:
   `./scripts/release.sh check 0.2.0`.
2. Merge that, and wait for `main` to go green. A tag on a commit whose checks
   have not passed is refused.
3. `git tag v0.2.0 && git push origin v0.2.0`. Publishing a GitHub release with a
   new `v0.2.0` tag does the same.
4. Approve it. The run waits, after building and scanning, until a reviewer of
   the `release` environment does.
5. Write the release notes on GitHub, if step 3 did not. While this is pre-alpha,
   mark it as a pre-release.

[`release.yml`](../.github/workflows/release.yml) does the rest: builds,
scans, waits for approval, pushes, signs, attaches a bill of materials, and
verifies its own signatures. All four images must scan clean before any is
pushed.

A version is never replaced. If a release stops half way, re-run its failed jobs;
if it is wrong, release the next one.

## What guards a release

These are repository settings, so nothing in the code notices if they go.

- **The `release` environment has a required reviewer.** Without one, pushing a
  tag publishes with nobody asked. "Prevent self-review" is off, because with a
  single maintainer nobody else could approve.
- **The "Version tags" ruleset** lets only repository admins create, move or
  delete a `v*` tag.

A new image takes its visibility from the repository that publishes
it: public from a public one, at once, and a public image cannot be made private
again. From a private repository, a cluster needs an image pull secret, which the
chart does not yet take.

## Checking an image

```bash
cosign verify ghcr.io/ultron13/plimsoll-api:0.1.12 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/ultron13/bonerepo/.github/workflows/release.yml@refs/tags/v0.1.12
```

The same with `verify-attestation --type cyclonedx` returns the bill of
materials.

## What the rehearsal does not cover

A pull request that touches the release, or sets a version, rehearses it against a temporary
registry with a throwaway key. Signing in to GitHub's registry and signing by the
workflow's own identity only happen in a real release, which checks its own
signatures before it reports success.
