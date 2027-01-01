# Installing Plimsoll

Every install is a copy of its own: your machine, your database, your people, secrets and
results. It reports to nobody, and one install knows nothing of another.

| You want | Use |
| --- | --- |
| To look at it, or change its code | `make dev`, in the [README](../README.md#quickstart). Its passwords are public: never for real use |
| To use it, on one server | This page |
| Many generators, or no single machine to depend on | [The Helm chart](../infrastructure/kubernetes/README.md) |

## One server

**What it needs**

- A Linux machine, x86-64, with no other job. Whoever controls Plimsoll's worker controls
  Docker, and so that machine.
- Four processors, 8 GB of memory and 50 GB of disk to begin with. Each generator takes two
  processors and 2 GB while a test runs.
- [Docker](https://docs.docker.com/engine/install/) with Compose 2.24 or later, and Git.
- For the people who use it, Chrome or Edge 111, Safari 16.4 or Firefox 128, or later.
- A name that leads to it, such as `plimsoll.example.com`, and ports 80 and 443.

**Install it**

```bash
git clone --branch v0.1.18 https://github.com/ultron13/bonerepo.git plimsoll
cd plimsoll
./infrastructure/single-server/server.sh install \
  --host plimsoll.example.com --admin you@example.com --organisation "Your company"
```

It makes its own passwords, downloads the signed images, starts everything and prints the
address with the password of the first administrator. That password is shown once. Sign in with
it, and change it under *Your password*.

[Releases](https://github.com/ultron13/bonerepo/releases) says which version is the latest.

**The certificate**

| Your server | Say |
| --- | --- |
| Can be reached from the internet under its name | Nothing. Let's Encrypt gives one, and it renews itself |
| Is on your own network, and you have a certificate | `--cert server.pem --key server.key`. The same command again puts in a new one |
| Is on your own network, and you have none | `--tls internal`. It makes one, and browsers warn until they trust it. The install says where to get what they have to trust |

There is no way without https: a session would be readable by whoever is on the way.

**The first test**

1. *Targets and secrets*: permit the system to test. Until then nothing may be tested.
2. *Projects*: make one, connect the Git repository with your plan, and make a test.
3. Validate it, then run it. *This server* is where its load comes from. How many generators
   it may have is a guess from the size of the machine. How many users one of them can drive
   depends on your plan: try, and look at the processor.

## Looking after it

`server.sh` is short for `./infrastructure/single-server/server.sh`.

| To | Use |
| --- | --- |
| See how it is | `server.sh status` |
| Stop it, or start it with changed settings | `server.sh stop`, `server.sh start` |
| Read its logs | `server.sh compose logs -f api worker` |
| Make a backup | `server.sh backup /mnt/backups/today` |
| Bring one back | `server.sh restore /mnt/backups/today` |
| Get in again when the only administrator forgot their password | `server.sh new-password you@example.com`. [More on passwords](operations.md#passwords) |

It starts again by itself with the machine.

**Your directory.** `~/plimsoll-server`, or what `PLIMSOLL_SERVER_DIR` says, has the
passwords in `settings.env` and your own settings in `extra.env`: a mail server, Git hosts
on your network. [Operations](operations.md#settings-that-matter-in-production) has them all.
**Keep a copy of this directory apart from the backups.** A backup does not have the key in
it, and without that key the secrets in the backup cannot be read.

**Upgrading**

```bash
git fetch --tags && git checkout v0.2.0     # the version you want
server.sh upgrade
```

It makes a backup first, then moves to the version of the files. It is away for a minute or
two; do it when no test runs. The backup is in `~/plimsoll-server/backups`, under a name that
begins with `before-`. If there is no room for one, nothing is upgraded: make one on another
disk with `server.sh backup`, and then `server.sh upgrade --no-backup`. They are never removed
for you. Keep the last one or two, and remove the older ones by hand.

**Going back to the version before**

The version before cannot use a database that a newer one has changed, and may not open what
a newer queue has saved. So both begin again empty, and the backup fills the database.
Everything since the upgrade is lost. **See that the backup is there first**, and that it has
a `plimsoll.dump` in it: the third line removes the database for good.

```bash
ls -l ~/plimsoll-server/backups/before-*
server.sh compose down
docker volume rm plimsoll-server_database plimsoll-server_queue
git checkout v0.1.10                        # the version you had
server.sh upgrade --no-backup
server.sh restore ~/plimsoll-server/backups/before-...
```

The queue holds only work that was under way, and no backup has it. Your settings, passwords
and certificate stay as they are.

**Moving to another machine.** Copy your directory and a backup there. Run the same `install`
command, then `server.sh restore`.

**Removing it.** `server.sh compose down` leaves the data, and `server.sh compose down -v`
removes that too, for good.

## A copy that you change

`install --build` makes the images from the files in front of you and downloads none of
Plimsoll's. It is also the way on another processor than x86-64, which nobody has tried.
`upgrade` builds again. The licence is [Apache 2.0](../LICENSE).

## What one server is not

- If the machine is away, so is Plimsoll, and so is a test that was running.
- The generators share the machine with everything else, so a large test can slow its own
  measurements. Watch the processor, or use the chart.
- Plimsoll is pre-alpha. [What has been tried, and what has not](enterprise-readiness.md) is
  written down.
