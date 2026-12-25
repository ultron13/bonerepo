# Governance

Plimsoll is small and says so. This is how it is decided on today, and how that changes
as people join.

## Today

One **maintainer**, [`ultron13`](https://github.com/ultron13), owns the repository. The
maintainer merges, releases, decides on [decision records](docs/adr/), and answers
security reports.

Automated help writes some of the code. It is held to the same review and the same
checks, and neither merges nor releases without the maintainer's word.

## How things are decided

- **Small changes**: a pull request, green checks, and the maintainer's merge.
- **Hard to undo** (a new service, engine, licence, data format or protocol): a decision
  record first, open for comment before it is accepted.
- **What comes next**: the [roadmap](docs/roadmap.md). To change it, open an issue with a
  user, a reason, and how we would know it works.
- **Security**: privately, as [SECURITY.md](SECURITY.md) says.

Disagreement is settled by a measurement where there can be one, and by the maintainer
where there cannot. The reasons are written down.

## Becoming a maintainer

Somebody who has had several changes merged, reviews others' well, and wants to. The
maintainers invite, and any of them may object. From two maintainers on, nobody merges
their own change to a security control, a release or this page.

From five, a steering group of three is chosen by the maintainers for a year, and decides
where maintainers cannot agree. We do not set up what nobody is there to fill.

## Conduct and licence

The [code of conduct](CODE_OF_CONDUCT.md) applies to everybody. The licence is
[Apache-2.0](LICENSE); contributors keep their copyright and sign off each commit
([CONTRIBUTING.md](CONTRIBUTING.md)).
