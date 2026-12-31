# Scope: what an enterprise platform needs, and where we are

The owner's scope for an open enterprise performance platform, held against this code on
2026-12-25. It adds to what is here. Where it asks for something we have already done
another way, the last section says so and why.

**Built** is on `main` and tested. **Partly** says what is missing. **Next** and
**Later** are in the [roadmap](roadmap.md), where the order is.

## People and access

| Asked for | State |
| --- | --- |
| Organisations, isolated from each other | Built, by the database itself |
| Users: invite, deactivate, bring back | Built |
| Roles and permissions | Built for an organisation: administrator, performance engineer, tester, viewer, guest |
| Membership and roles for a project | Built: open or for members only, with four roles ([access to a project](architecture/08-project-access.md)). Roles from groups in single sign-on: [designed](architecture/09-roles-from-groups.md), and next |
| Departments and teams | Later, through groups from single sign-on rather than a tree of our own |
| Single sign-on | Built: OpenID Connect, with groups to roles. SAML through a provider that speaks both, such as Keycloak |
| Two-factor sign-in | Through single sign-on. For local accounts: later |
| Passwords | Built: the first one is replaced when it is first used, everybody can change theirs, and an administrator gives a new one when it is forgotten ([passwords](operations.md#passwords)). No mail with a link |
| Audit trail | Built, with an API and a feed that also has what was refused. No page yet |

## Projects and tests

| Asked for | State |
| --- | --- |
| Create, edit and archive projects | Built |
| Limits for a project: targets, users, duration | Built |
| Environments | Partly. A project has one name for it. Several, each with its own targets: later |
| Create and edit tests; users, duration, ramp-up | Built |
| Test data: the same for all, or rows of its own for each generator or user | Built, [in the manifest](architecture/07-script-repos.md#data-files). Files over 32 MiB: later |
| Copy a test | Built |
| History of a test's settings | Partly. Every run keeps the settings it ran with; the test keeps only the latest |
| Fixed rate, steps, spikes, ramp-down | Built, for [new users at a rate](adr/0012-load-as-a-rate.md). Steps in a number of users who stay: not now |
| Approval before a run | Later. Two pairs of eyes on a run above a size |
| Schedules: once, or again and again | Built |

## Scripts

| Asked for | State |
| --- | --- |
| JMeter | Built |
| Help with writing plans | Built: [a guide](writing-plans.md), three plans to copy, and advice on yours |
| k6 | Proposed, [ADR-0009](adr/0009-k6-as-the-second-engine.md) |
| Gatling | Not now. Its results file is undocumented. See [tools](tools.md) |
| Versions, owners, history | Built, by Git: every run is tied to a commit |
| Check before running | Built: every problem at once, unknown elements refused. And a [check run](architecture/02-execution-plane.md#a-check-run): one user, once, with every request and answer. And [advice](architecture/07-script-repos.md#advice-about-a-plan) on what the plan measures badly |
| Dependencies and plugins | Partly. JMeter's own are locked. Plugins are listed and not installed |

## Running

| Asked for | State |
| --- | --- |
| Many generators, on Docker or Kubernetes | Built |
| Stop, cancel, history, recovery from a lost worker | Built |
| Stops by itself when the target is failing | Built |
| Only authorised targets | Built twice over: the policy, and the network for each run |
| Highest number of users, longest duration | Built, for each project and the organisation |
| Stop everything at once | Built |
| Highest request rate | Partly. A test at a rate has a highest number of users at once, inside the limits. A limit on the rate itself: later |
| "The generator was the limit" | Built, for the processor: [ADR-0011](adr/0011-when-the-generator-was-the-limit.md). Memory: later |

## Results

| Asked for | State |
| --- | --- |
| Average, lowest, highest, 90th, 95th, 99th, errors, throughput | Built, merged from histograms and never averaged |
| Limits for each transaction | Built |
| Live view | Built: charts of response time, errors, throughput and users, and the latest windows |
| Compare runs, and with a baseline | Built |
| Trend over many runs | Later |
| CPU, memory, network and disk of the system under test | Later, read from Prometheus |
| Reports: PDF, HTML | Built |
| Reports: CSV, for a spreadsheet | Built |

## Telling people

| Asked for | State |
| --- | --- |
| Email, Teams, Slack, webhooks | Built, for how a run ended |
| The result of a run in the pull request | Built, for GitHub: [on the commit it tested](architecture/07-script-repos.md#github-integration). Other Git hosts: later |
| A run started, a schedule is near, approval asked for | Later, with the features they are about |
| In the application | Later |

## Running the platform

| Asked for | State |
| --- | --- |
| Containers, Helm chart, health checks | Built |
| Metrics, alerts, dashboard | Built |
| Backup and rehearsed restore | Built for one Docker host, with one command. For Kubernetes: later |
| Signed releases, scans, secrets checks, workflow checks | Built |
| Terraform | Later, as an example for one cloud |
| Capacity, measured | Next to be done properly. No figure is given until it is |

## Asked for, and done differently on purpose

Each has a cost, and changing one is a decision record and not an edit to this page.

| Asked for | Here | Why |
| --- | --- | --- |
| A service for each module behind an API gateway | One control plane, one worker | One team, one release. Modules are kept apart in code. [ADR-0001](adr/0001-modular-monolith.md) |
| Java and Spring Boot, or Python and FastAPI | Python and FastAPI | The scope allows either, and this one is built |
| RabbitMQ, or Kafka | Redis Streams | One service fewer to run, behind an interface. [ADR-0005](adr/0005-redis-streams-over-rabbitmq.md) |
| A time-series database | PostgreSQL | Any cloud's will do. [ADR-0008](adr/0008-any-postgresql-will-do.md) |
| Upload scripts | Git | History, review and ownership for nothing. A way in for plans that are not in Git yet is on the roadmap. [ADR-0002](adr/0002-git-sourced-scripts.md) |
| Generators that register and wait | Made for each run, gone after it | Nothing idle, nothing left over from the last run. [ADR-0003](adr/0003-kubernetes-native-generators.md) |
| Keycloak included | Any OpenID Connect provider | Yours, probably, and not one more to run |
| Our own dashboards for infrastructure | Grafana | It is better at it |
| "Executions" in addresses and names | "Runs" | It is the same thing, and pipelines already use it |
| Two-week sprints and their meetings | A ranked list, one piece at a time | [How the team works](team.md). A team that grows can add them |

## The first complete path

The scope asks for one working path from end to end before breadth: an administrator
makes an organisation and its users; an engineer makes a project, connects a plan, and
says where it may run; the plan is checked; an authorised person starts it; generators
run it; results are kept and shown; a report is made. **All of it works today**, and CI
does it on every change, with one difference: the plan comes from Git and is not uploaded.
