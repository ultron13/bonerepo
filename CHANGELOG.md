# Changelog

What changes for somebody who runs or uses Plimsoll. Each
[release](https://github.com/ultron13/bonerepo/releases) has the full notes and how to
upgrade. Versions follow [semantic versioning](https://semver.org); before 1.0, a minor
version may change an interface.

## 0.1.20 (2027-01-02)

**Upgrade.** Guesses at a password could be sent all at once and get past the limit, and a test
with a handful of users could pass with most of them missing. The database does not change.

### Before you upgrade

- **A plan whose host is a property or variable that the plan itself sets on its way is refused
  now**, and the check says that only the run would know it. Give such a host from outside.
- **A test with very few users for each generator may be `INCONCLUSIVE` now** where it passed: with
  fewer than five on a generator, all of them have to come. The command then ends with 4. Verdicts
  that are there already do not change.
- Use the generator image of this version. With an older one, reading results with very long errors
  is still slow.

### Fixed

- **With very few users for a generator, most of them could be missing from a `PASS`.** One of three
  was enough. Never more than a fifth may be missing now, so with fewer than five all have to come.
- **A run failed when its errors quoted pages of thousands of lines.** Reading one part of its
  results could take a minute. It takes a moment now. It takes the generator image of this version.
- **A run is no longer given up because the database was away for a minute.** The generators went
  on, and nobody could write their heartbeats down. As soon as the database was back, the worker
  took them for lost and failed the run. It now gives them their full time again from then on.
- **Stop and Cancel said that nothing had been done, when it had.** With Redis out of reach, both
  answered 503 and "the request was not applied". The run was stopped all the same, and its
  generators heard it with their next heartbeat. The answer is now that of the run.
- **Generators that a dead worker had made are removed when the run is cancelled.** Where the worker
  died before it wrote them down, and the run was ended before another took it, nobody looked for
  them, and they stayed until their own time was up.
- **A slow receiver keeps nobody else waiting.** Messages to Slack, Teams and mail, and results on
  commits, were sent one after the other for every organisation, and results to InfluxDB in rounds
  that lasted as long as the slowest. Each is now sent on its own, and no destination for results
  gets more than two of the eight places.
- **The hourly clearing goes on when one part of it fails.** With the file storage out of reach, old
  measurements were not cleared either.
- **A run that cannot start because the file storage is away says so.** It blamed the repository of
  the test plan.
- **Variables that a script or a database query sets were called missing.** JMeter saves a quote in
  a script as `&quot;`, and that was not read.

### Security

- **Guesses at a password that came all at once were not counted until later.** Of 200 sent together
  22 were looked at, and not 8. Each waits for those before it now. Many who know the password may
  still come at once.
- **A repository could point at places where webhooks may not.** At Azure's own host, and through
  NAT64 or 6to4 at a cloud's credentials or a private network, where the network has such a way. One
  check is asked for both now.
- **A host that a plan sets while it runs was judged by its default.** With `__setProperty`, from a
  script, or from the result of a query. The network's limits held it back; the check did not say
  so.
- **A plan written by hand could still hide a part that is switched off** from the check, with a
  second name for it or a number in the path to it. JMeter never saves one like that.

## 0.1.19 (2027-01-02)

**Upgrade.** A run could pass although the target had hung for most of it, and restoring half a
backup deleted the database that worked. The database does not change.

### Before you upgrade

- **A test that passed may be `INCONCLUSIVE` now**, and the command then ends with 4: when nothing
  came back for some time, or there are no results of the end. The run says which, and for how
  long. Verdicts that are there already do not change.
- **A generator stops when its machine has less than 64 MB free**, and the run fails. Look at the
  disks of those machines first.
- **Runs whose generators cannot be made** are ended ten minutes after the upgrade, and say why.
- Use the generator image of this version. With an older one, a full disk is noticed only when the
  results end long before the load, and a set-up group can still make a good run `INCONCLUSIVE`.
- **`scripts/restore.sh` refuses a backup without a `MANIFEST`**, or one whose dump cannot be read to
  its end, and ends with 3. `SKIP_WHOLE=1` restores what there is.

### Fixed

- **Restoring half a backup deleted the database that worked.** One that was interrupted, or a copy
  that broke off, was found out after that. It is looked at first now. A backup says how large
  its dump is and how many files it has, so that missing files are noticed too.
- **Measurements came back too slowly after a short outage.** What a worker had read and could not
  write, or had not written when it was killed, was taken back 100 messages a minute. A large run
  that ended soon after was called incomplete. All of it is taken back at once now.
- **With two workers, an address that a run had been let through to could be closed again.** When a
  target's name moved to other addresses during a run, each worker wrote the network limits from
  what it had seen itself. The chart has two workers unless told otherwise. They add to what is
  there now. On Docker, a worker that takes a run over leaves its network guard alone.
- **A run could pass on part of its results when the disk of a generator's machine was full.** JMeter
  says nothing when a result does not fit, and goes on. What it could write was judged as if it
  were all. A generator stops now while there are still 64 MB, and the run fails and says why. It
  takes the generator image of this version.
- **A run whose generators could not be made never ended.** 0.1.17 was to end it after ten minutes,
  and did not: each new try began them again. It was seen with a pool for Kubernetes on an
  installation that has only Docker.
- **A run could pass although nothing came back for most of it.** A target that hangs for 45 of 60
  seconds is in the results as one slow answer for each user, and a percentile does not show
  that. Such a run is `INCONCLUSIVE` now, and says for how long. So is one whose results end
  before its load does, as when a generator's disk is full.
- **A run that ended early could pass when its files could not be stored.** The generator was still
  sending them when the run was judged, and was left out.
- **A good run was `INCONCLUSIVE` when it had a set-up group of ten seconds or more, or requests of
  some twenty.** The one user who prepares was counted as the load, and users who waited for
  their last answer as gone. It takes the generator image of this version.

## 0.1.18 (2027-01-01)

**Recommended.** Mostly for installations in a cloud, and for those where somebody can be in
several organisations. The database does not change.

### Before you upgrade

- **A target policy that names one of the newly blocked addresses** is refused the next time it
  is saved: `100.100.100.200`, `168.63.129.16`, `192.0.0.192`, `fd20:ce::254`,
  `fd00:c1::a9fe:a9fe`, and a blocked one behind `64:ff9b::/96`. A wider range is not refused.
- **A sign-in with a password takes a little longer**, about a tenth of a second where it was
  measured.
- **`scripts/restore.sh` ends with 3**, and no longer with 1, when it has changed nothing. Look at
  this if a script of yours calls it. For backups of 0.1.17 or before, the room they need is
  estimated; `SKIP_ROOM=1` goes on all the same.
- Use the generator image of this version. An older one goes on working, and the network limits
  that the worker sets close the new addresses for it too.

### Fixed

- **A worker could still make a generator after it had let go of its run.** Docker was asked and
  nobody waited for the answer. The next worker met the name, and failed the run with "The
  generators could not be created." The first waits now, and the second goes on with what it finds.
- **A restore did not look whether there was room for it.** It had replaced the database by the
  time the disk was full, and needed the size of all files once more than it had to. It looks
  first now, and changes nothing when there is too little. Files that are there already are not
  sent again. On one server, Plimsoll starts again when nothing was restored; before, it stayed
  stopped.

### Security

- **Some addresses at which a cloud answers its own machines were not blocked.** Those of Alibaba
  Cloud, of Azure's host, of Google Cloud and Oracle Cloud over IPv6, and `169.254.169.254` through
  NAT64. It took a permitted range or name that leads there. They are closed now whatever the
  policy says, and the rest of such a range stays open. Webhooks and Git do not go there either.
- **How long a refused sign-in took told whether the address is in two organisations.** Each now
  takes as long as that one did, which is a little longer. Somebody in three or more still takes
  longer than that.

## 0.1.17 (2027-01-01)

**Upgrade.** A run could stay unfinished for good when what it needed did not answer, and a
disabled part of a plan could run without having been checked. The database does not change.

### Before you upgrade

- **A plan with a Module Controller may be refused that ran before.** What such a controller runs
  is checked now although it is disabled. Validate those tests first, and permit what the part
  needs.
- **Cancel runs that are stuck**, if you no longer want them. One that waits for its network
  limits is tried once more: it starts if they can be put in place now, and fails if not.
- **After a worker is killed and started again**, its runs wait for up to 30 seconds. Before, they
  went on at once. Generators are not affected.
- Use the generator image of this version. An older one goes on working, without the fix for very
  long error texts. The check before a run covers disabled parts either way.

### Fixed

- **A run whose Docker or cluster did not answer never ended.** It stayed where it was, without a
  reason, and counted against the limits until somebody cancelled it. It fails now and says where
  to look. The same held for a pool for Kubernetes on an installation that has only Docker.
- **A run whose network limits were refused stayed `STARTING` for good.** With every generator
  ready there was no limit on how long. It fails after five minutes now and says that it sent
  nothing, or at once when the worker may not change network policies.
- **A moment without Redis or the database could fail a run that was being prepared.** The worker
  began it a second time beside itself, and it ended with "The generators could not be created."
  Two workers on one machine could do the same to each other.
- **A worker did nothing more when Redis came back empty**, until it was restarted.
- **One very long error text ended the live figures of a run.** An assertion that quotes an answer
  of more than 128 KiB was too much to read. The load went on uncounted, a test that was to stop
  on errors did not, and the run failed at its end. Such a text is read now. Should results not be
  readable for another reason, the load stops at once. This needs the new generator image.
- **One organisation's slow Git server held up everybody's checks and starts.** Four operations at
  a time were shared by all. There are eight now: one organisation alone still gets four, and
  there is room for the next. Waiting ends after four minutes and says why.

### Security

- **A part of a plan could run without having been checked.** A Module Controller runs a part that
  is disabled where it stands, and the checks left out whatever is disabled: its targets, its
  scripts and its programs. They read it now. A plan may be refused that ran before: permit what
  the part needs, or take the controller out. The network limits of a run held all the same,
  except on a cluster that does not apply network policies.

## 0.1.16 (2027-01-01)

**Upgrade.** A test could pass that had not had its load, or on its last few requests. And if
several organisations share your installation, one could take it away from the others. The database
does not change.

### Before you upgrade

- **A pipeline may stop passing, and be right to.** A test that was over early, lost its users, or
  had nearly nothing after its ramp-up passed before. Now it fails, or is `INCONCLUSIVE` with exit
  code 4, and says why.
- **A plan that ends by itself needs a duration to match.** One of five minutes that is done after
  two is inconclusive.
- **Look again at a baseline** that such a run became.
- Generators of a version before can stay. One of this version says itself how long its load
  lasted; for an older one its last word stands for that, which comes a little later.

### Fixed

- **A run with less load than it was asked for passed.** Users who stop at an error, data that
  runs out, a set number of loops, or somebody who presses *Stop*: the run was over early or had
  a few users left, and a target with less to do looks better for it. Such a run is
  `INCONCLUSIVE` now, exit code 4, and says how much there was. A limit that it broke is broken
  all the same. A plan that is meant to end by itself needs a duration to match.
- **A few requests could decide for thousands.** Limits are held against what came after the
  ramp-up. With a ramp-up nearly as long as its test that was a handful, and a slow run passed.
  With fewer than a hundred requests there, and less than half of the run's, the whole run is
  judged now, and the verdict says so. A test like that may fail that passed before: give it more
  time after the ramp-up.

### Security

- **One organisation could see where another's people sign in from.** A wrong password is written
  into the audit log of each organisation that has the address, since 0.1.15, with the network
  address it came from. Any organisation can invite any address. It says only that its own account
  was tried now, when the address is in more than one. The API's own log has the rest.
- **An account in a second organisation took the limit off password guessing.** Eight wrong
  passwords close an account for a quarter of an hour, and a right one clears the count. Since
  0.1.15 an address can be in two organisations, and signing in to one cleared it for the other as
  well. Each account has a count of its own now. The limit for the source of the guesses held.
- **One organisation's sign-in provider could stop Plimsoll for everybody.** Beginning a single
  sign-on kept a database connection while the provider was asked, and there are 15 for all
  organisations. When a provider did not answer, enough people who tried to sign in used them
  all, and it took no account to be one of them. Nothing waits for somebody else's server with a
  connection in its hand now.

## 0.1.15 (2026-12-31)

**Upgrade if several organisations share your installation, or people whom you do not trust write
its test plans**, because of the security fixes below. The database changes, and an upgrade does
that itself.

### Before you upgrade

- **On Kubernetes, upgrade when no test runs.** The network rules change, and a generator that
  loses its connection during the upgrade cannot come back.
- **If you wrote the network rules or `PLIMSOLL_INTERNAL_API_URL` yourself:** generators now reach
  the API at port 8001. Port 8000 still answers them, so nothing breaks before you change it.

### Changed

- **A script that signs in with a password** can get `409` with `details.organizations`, for
  somebody who has the same address and the same password in two organisations. It then sends
  `organization`, with the slug of one.

### Security

- **A plan could guess passwords without being slowed down.** Behind a proxy the API believes what
  a request says about its address, and generators reached the API without the proxy. They now
  have a port of their own, 8001, which answers nothing but their own channel, and the network
  opens no other to them.
- **One organisation could keep the people of another out.** An address had one account on a whole
  installation, and whoever invited it first had it. Its owner could then be invited nowhere else,
  nor sign in through their own provider. An address belongs to each organisation on its own now.
  At sign-in the password decides whose account it is. If it is the same in two, the page asks
  which.
- **Beginning a single sign-on is limited** to 120 a minute from one address, and the provider's
  description of itself is kept for five minutes. A stranger could begin so many that the
  provider stops answering, and then nobody signs in.
- **After a change of the client ID, an address stayed enough to be known by.** Everybody is
  matched by their address once more then, until they sign in. At a provider that gives the same
  id in every application that never ended, so somebody new with an old address came into the old
  account. It ends with the first sign-in now. The page says what a new client ID does before it
  is saved, and the audit log has everybody who was known anew
  ([single sign-on](docs/operations.md#single-sign-on)). **Look under *People* for whoever has
  left and is still active**, if you ever changed it.

### Fixed

- **A backup could fill the disk, and stop the database with it.** It needed the space of every
  file three times. Now it needs it once, asks first whether that is free, and writes nothing if
  not. An upgrade then does not begin. After one, `server.sh` says how many backups there are
  from before upgrades, because none is ever removed.

## 0.1.14 (2026-12-31)

**Upgrade if more than one person uses it, or anybody may forget a password**, because of the
security fixes below. The database changes, and an upgrade does that itself.

### Before you upgrade

- **A script that signs in with a temporary password** now gets `403 PASSWORD_CHANGE_REQUIRED`,
  and has to send `newPassword` as well. API keys, and accounts that are there already, are not
  affected.
- **With single sign-on, whoever has signed in through your provider can no longer use a
  password**, if they were invited with one. Keep one administrator who never signs in
  through the provider and knows their password, for the day it breaks
  ([single sign-on](docs/operations.md#single-sign-on)).

### Added

- **Everybody can change their own password**, under *Your password*. It ends their other
  sessions.

### Security

- **A password could not be changed or replaced.** Whoever forgot theirs was locked out, a stolen
  one stayed good, and an organisation whose only administrator forgot it was lost. Administrators
  now have *New password* under *People*, and `server.sh new-password` or
  `python -m plimsoll_api.new_password` works when no administrator can sign in
  ([passwords](docs/operations.md#passwords)).
- **A temporary password opens nothing any more until its owner has replaced it.** The invitation
  said so, and it was not so.
- **A password went round single sign-on.** Somebody who was invited with a password, and later
  signed in through the provider, could go on with the password after they were removed from a
  group or from the provider, and kept a role from a group for up to 30 days.
- **Two administrators who removed each other at the same moment left nobody to administer the
  organisation**, and nothing in Plimsoll could bring it back. Now one of them is refused.
- **The API keys of somebody who is deactivated went on working, and no page said so.** They
  still work, because a pipeline may need them. *People* now lists them under that person, with a
  button to revoke each, and *API keys* says who made each key. A key that was made with another
  key counts as made by the same person. Keys that were made with a key before this version show
  nobody.

### Fixed

- **With more than one worker, two could work on the same run** after Redis failed to answer once.
  A worker now asks again, and stops working on a run before another can have it.

## 0.1.13 (2026-12-31)

**Upgrade if anybody signs in through an identity provider**, because of the security fix below.
The database changes, and an upgrade does that itself.

### Security

- **With single sign-on, somebody is known by your provider's own id for them, and not by their
  address.** When an address was given to somebody new, that person came into the account of
  whoever had it before, with everything they may do. Now they do not get in, and an
  administrator says under *People* whether it is still the same person. Whoever signed in
  before is known from the audit log.

  **An address that somebody new already signed in with stays theirs:** who signed in last is
  taken to be the person. If your company gives addresses on, look for them under *People* and in
  the members of each project, and take away what was not meant for them.

### Changed

- Somebody whose address changes at your provider keeps their account, and has the new address
  here from their next sign-in. That is also the one to sign in with, for whoever has a password
  as well.

## 0.1.12 (2026-12-30)

**Upgrade if anybody signs in through Google**, because of the security fix below. If you use
single sign-on, read *Changed* first. The database changes, and an upgrade does that itself.

### Added

- **A group of your identity provider can have a role**, in one project or in the organisation.
  Whoever is in it has that role when they sign in, and loses it when they leave the group and
  sign in again. A project's administrators do it on the project's page, and an administrator
  for the whole organisation under *Single sign-on*.
  [How it works](docs/operations.md#single-sign-on).
- **People** says where a role comes from and when it was last confirmed, and *Not chosen* takes
  back one that was given by hand.
- When a session ends, the page says so and stays, and what you typed can be kept.
- Before single sign-on is turned off, the page says who could no longer sign in.
- Somebody who signs in and whom nobody gave a role can be a guest and not a viewer.

### Changed

- **After 12 hours, single sign-on asks your provider again** who somebody is, and not after 14
  days. It begins as soon as any group has a role here. **With an administrators' group, that is
  when you upgrade.** At most providers it is one click, and leads back to the page where you
  were. An administrator can choose from 1 hour to 14 days. Passwords are not concerned.
- **A role that you give under *People* stays.** Until now each single sign-on made everybody a
  viewer again who was not in the administrators' group. Administrators still come from that
  group alone, when one is set. **Look at who has which role before you upgrade:** what you gave
  since somebody's last sign-in now lasts.

### Security

- **A private Google account with a company's address no longer gets in.** Anybody can make one
  with the address they have at work, and keep it when they leave. Accounts of Google Workspace
  and `@gmail.com` addresses are not concerned. Who signs in with Google: look under *People*
  for somebody who should not be there.

### Fixed

- **Signing in with Okta.** It says somewhere else than Plimsoll looked whether an address is
  verified, so by its documentation nobody could sign in. Its groups are asked for as well.
- An issuer that ends in a slash, as with Auth0 and older Entra ID, refused everybody.
- The hint about the claims that Entra ID needs was missing when the address was missing too.
- **Replacing the single sign-on settings took the administrators' group away** when its field was
  left empty, and the form began empty. It begins with what is set now.

## 0.1.11 (2026-12-30)

**Upgrade if you sign in through an identity provider**, and first look at who is in your
administrators' group there. The database does not change.

### Changed

- **The interface needs a newer browser:** Chrome or Edge 111, Safari 16.4, Firefox 128, or
  later than these. It moved to Tailwind 4 and looks as it did.

### Fixed

- **Signing in with Microsoft Entra ID.** Nobody could, because it never says that an address
  is verified in the usual way. Its own mark is taken now.
  [What to set there](docs/operations.md#single-sign-on).
- **Somebody in more groups than the provider sends** was read as being in none, and an
  administrator became a viewer. Their role stays as it was now, and it is in the audit log.
- The only group of somebody was not read when the provider sent it as a word and not as a
  list. **Look at who is in your administrators' group:** somebody who was passed over because
  of this becomes an administrator at their next sign-in.
- **The results of a run on a phone.** The tables were wider than the page, and their numbers
  nearly touched. A table now moves sideways in its own box, and the name of the transaction
  stays in view.

## 0.1.10 (2026-12-29)

**Upgrade if you run Plimsoll on one server.** Its proxy, which faces your network, has
security fixes. The database does not change.

### Changed

- Valkey 9.2, SeaweedFS 4.59 and Caddy 2.11.9, which has security fixes for the proxy in
  front of a single-server install.
- FastAPI and boto3 have their latest fixes.

### Fixed

- **Going back to the version before, on one server.** The steps in the
  [install guide](docs/install.md) did not work: the version before cannot use a newer
  database or open a newer queue. The guide has all the steps now, and the test of the
  install goes from the last release to the new version and back.

## 0.1.9 (2026-12-29)

**Upgrade if you run 0.1.8 or earlier.** A restore of a backup left out every file, and there
are fixes for access and for connections.

### Security

- **A generator reaches the API and the file storage on their own port only.** Whatever else
  listens at those addresses was open to a plan as well. A permitted target is open on every
  port, as before.
- **The SSH key of a Git host is remembered.** What the host shows the first time that a stored
  SSH key is used is kept, and asked for each time after. A host that shows another one is
  refused. An administrator sees by which key a host is known under Targets and secrets, can
  give it with the secret, and can forget it when the Git host has new ones. Compare it with
  what your Git host publishes.
- An SSH connection goes to the address that was checked, as an https one already did.
- **A single sign-on ends in the browser that began it.** A cookie ties the two together, for
  ten minutes. Somebody who is half way through a sign-in while you upgrade starts it again.
- **The live view of a run closes within seconds** when whoever watches is deactivated. It
  stayed open until the run ended. After a change of role the page asks again with the new one.

### Added

- **Plimsoll installs on one server with one command**, for real use: its own passwords,
  https, the first administrator and somewhere to run load. `server.sh` also upgrades it, and
  makes and restores backups. [Installing](docs/install.md) says how. Until now the choice was
  a development stack, whose passwords are public, or Kubernetes.

### Fixed

- **A restore left out every file of every run, and did not say so.** The database came back
  whole; the raw results and plans did not reach the storage. `scripts/restore.sh` now counts
  them and stops if one is missing. The backups themselves are whole.
- A restore no longer stops because something still has the database open.
- A private key for SSH can be pasted under Targets and secrets. The field had one line, and
  the browser dropped the line breaks, so the key did not work.
- Inviting an address that cannot be used no longer says that it is "already in this
  organisation", which was not always true.
- A first single sign-on with such an address says that no account could be made, and does not
  end in an internal error.
- **A percentile of few requests could be one request too low.** Of sixty, the 99th was the
  second slowest and the slowest was in no figure but the maximum. It is now the time within
  which at least that share was done. Runs with thousands of requests hardly change. In a run
  of under a hundred, the 99th percentile is now the slowest request, so a limit on it can
  fail where it passed. Runs that have ended keep the figures they had.
- No percentile is shown above the maximum beside it any more. It could be, by up to 0.1%.

### Changed

- The first page says of which test and project each run is, and on which day it started. The
  API gives `testName` and `projectName` in its lists of runs.

### Upgrading

- **Kubernetes: say on which ports your object store listens**, as `ports: [443]` beside each
  `cidr` in `generators.objectStoreEgress`. Without it `helm upgrade` stops before it changes
  anything, and says so. For a store in the cluster it is the pod's port. Azure and Google need
  nothing.
- One migration, `0030`, which adds a column. Hosts are remembered at their first use after
  the upgrade.
- A repository over ssh needs a Git SSH key as its credential. Without one it never worked, and
  now says so.
- **If you have restored a backup with an earlier version**, its runs have figures and no files.
  [Put only the files back](docs/operations.md#files-that-an-earlier-restore-left-out).
  Restoring all of it again would also undo everything since.
- Generator pools can stay on `plimsoll-generator:0.1.8`: the generator itself is the same.

## 0.1.8 (2026-12-29)

### Security

- **A plan has to be written as JMeter writes it.** JMeter loads more than it saves, and a plan
  edited by hand could be one thing to JMeter and another to the checks before a run. Such a
  plan is refused now, and the reason names the element. Whatever JMeter saved is fine; if
  yours is refused, open it in JMeter and save it again.
- **A generator can no longer fill the disk of its machine.** It may write 10 GB: its results,
  its log and whatever a plan saves. One that comes near is stopped, keeps what it measured
  and says why; one that goes past it is ended, alone. Before, it took the disk from
  everything beside it. For very long tests at a high rate, share the load among more
  generators or raise `PLIMSOLL_GENERATOR_DISK_LIMIT` (`generators.diskLimit` in the chart).

### Fixed

- **A long run no longer needs more memory to be judged than a short one.** Eight hours of
  fifty transactions took a worker 850 MB of its 1 GB and three minutes. They take some 150 MB
  and half a minute now, whatever the length, and the figures are the same to the last digit.
- **A worker that was killed while it judged a run began again for ever**, and the run never
  ended. After five attempts, by whichever worker, the run is closed as failed and says that
  its results could not be evaluated.
- The page of a run that goes on no longer merges all of it at each look. A measurement that
  arrives more than fifteen seconds late is in the figures when the run ends, as it was in the
  charts already.

### Changed

- Stored secrets are encrypted with `cryptography` 51, which brings OpenSSL 4.1. What is stored
  opens as before, with either version.

### Upgrading

- **Point generator pools at `plimsoll-generator:0.1.8`.** One of 0.1.7 goes on working. It
  does not stop by itself when its disk fills, and does not check the plan a second time; the
  first check and the hard limit hold for it as well.
- **If a plan was written by hand or by another tool**, validate its test after upgrading.
- **If your cluster has a quota on `ephemeral-storage`**, each generator asks for 1 GB of it now
  and may use 10.
- The database does not change, so going back to 0.1.7 is possible at any time.

## 0.1.7 (2026-12-28)

### Added

- **Members and roles in a project**: project administrator, engineer, tester and viewer. On
  the project's page, under "Who can see it". Whoever makes a project administers it.
- **Closing a project** to everybody but its members and the organisation's administrators.
  Before you do, it says who loses sight of it, which schedules stop, and what still receives
  its results.
- **Guests**, who see only the projects they are added to.
- **New projects can begin closed**, under People. They begin open until you say so.
- **A secret for one project.** No plan or repository of another project can use it, and a plan
  finds its own project's before a shared one of the same name.
- **An API key for some projects**, which sees, starts and stops nothing else.

What is stored already is for every project, and stays so. Every project stays open, and
nobody gains or loses anything by upgrading. Going back to 0.1.6 is refused while a project is
closed, while there is a secret or a key for one, and while there is a guest: 0.1.6 would open
the first three to all, and does not know the last.

Wait until every server is upgraded before you add a guest, close a project, or make a secret
or a key for one. A 0.1.6 server beside the new ones refuses such a key and does not find such
a secret, and its page of people fails once there is a guest.

### Changed

- "Stop every run" stops what you may stop, and says how many go on.
- Pages offer what your role in that project permits, and no buttons that would be refused.
- A schedule turns itself off when its person can no longer run tests in that project.
- What you cannot see answers 404 before anything is said of your role. For somebody who can
  see it, too little a role is 403 as before.
- The tests, runs and repositories of a project that does not exist answer 404, and no
  longer an empty list.
- An `Idempotency-Key` used again for a test that does not exist answers 404, and no longer
  that the key was used.
- The live view of a run that is no longer there closes with 4404, and not as if it had ended.

### Fixed

- **A target that stopped answering could pass.** Requests without an answer are in no
  result. A run whose users still wait half a minute after its load is over fails now, as
  "Everybody got an answer", even with no limits. This needs the new generator image, and
  earlier versions have the fault. Set a response timeout in the plan, and each counts as an
  error that your limits judge.
- **A request that was sent on elsewhere was counted once for every step**, and so was a page
  once more for everything on it that your plan fetches. JMeter writes those steps as results,
  "Sign in-0" and "Sign in-1". They are left out of the numbers now, and stay in the raw
  results. The request itself has the time of all of them, and fails if one that matters does.
  If your plans follow redirects or fetch embedded resources, expect fewer requests, a lower
  throughput and other percentiles than before, often a higher error rate, and set your
  baselines and limits again. Earlier versions have the fault.
- A Transaction Controller called the same as a request was counted as that request. It is
  shown as "Name (group)" now, and a limit on the name is about the request.
- A test can only use the repositories of its own project. One made over the API with another
  project's is refused when it starts, and says what to do.

### Upgrading

- **Point generator pools at `plimsoll-generator:0.1.7`.** One of 0.1.6 goes on working, and
  goes on counting the steps of a request and passing a target that stopped answering.
- **Set a response timeout** in every plan, once, in HTTP Request Defaults.
- **If a plan follows redirects or fetches embedded resources**, run it again before you trust
  its limits, and choose a new baseline. Its numbers from before are not comparable.
- Run the migrations as usual. There are three, `0027` to `0029`, and they only add.

## 0.1.6 (2026-12-27)

### Added
- **A check run**: "Check the plan" on a test's page, or `--check` for the command. One user
  goes through the plan once, and you see each request, its answer, and what an assertion
  expected. Stored values, passwords and tokens are left out.
- **Advice about a plan**: what makes it measure less than it seems to, by the name of the
  element and with what to do. For example, users that never pause, answers that nothing
  looks at, or a transaction that counts pauses as waiting. It is under "Look for problems"
  on a test's page, beside the results of a run, in the build log, and when a repository is
  verified. It never stops a run.
- **Results in GitHub**: the result of a run on the commit it tested, and so in its pull
  request. Off until you choose a token, under "Results in GitHub" beside a repository.
- [A guide to writing plans](docs/writing-plans.md), with three to copy in `examples/plans`.

### Changed
- An identity provider for single sign-on has to be at a public address, as a webhook's
  receiver has, or be named by whoever runs Plimsoll.

### Fixed
- A generator image that is too old was refused in a sentence that began twice.
- The demo's "Checkout journey" counted its users' pauses as time they waited. Compare new
  runs of the demo with new ones.

### Upgrading
- **If your identity provider is on a private network, name it before you upgrade**, or
  nobody can sign in through it: `PLIMSOLL_OIDC_ALLOWED_HOSTS`, or `config.oidcAllowedHosts`
  in the chart. The same if the API reaches it only through a proxy. Signing in with a
  password is not affected.
- Run the migrations as usual. There is one, and it only adds.
- Point generator pools at `plimsoll-generator:0.1.6`. A check run needs it, and is refused
  with an older one. Load tests go on working.

## 0.1.5 (2026-12-27)

### Added
- What was refused is an event: a wrong password, a throttled caller, a session used
  twice, a target that is not permitted. Each is counted, and is in the audit log and the
  feed to your SIEM.
- What an API key did names the key, in the feed and as a filter of the audit log.
- `GET /webhooks` says what waits, since when a receiver fails and why.
  `POST /webhooks/{id}/resume` starts a suspended one again.
- Two alerts: a receiver that is away, and one that was given up on.
- **A run says when its generators were the limit.** One that was held back for want of
  processor makes the run `INCONCLUSIVE`, exit 4, and is named with when. The application
  is not blamed for it.
- A generator whose clock is wrong is corrected.
- **Limits and baselines use the steady part of a run**, from when all users are there.
  The page, the report and the table show it beside the whole run.
- **Charts**: response times, errors, throughput and active users over time, live and
  afterwards, for all requests or one transaction. A reload keeps everything, and a run
  keeps its charts when its measurements are past their retention.
- **Data files are shared out** when the manifest asks: `partitioned` gives each generator
  rows of its own, and `unique` each virtual user. A test with too few rows does not start.
- **Load as a rate**: new users who keep arriving, at a steady rate, in steps or in a spike.
  A target that stalls is still sent all of it, so the stall is in the percentiles. The plan
  needs an Open Model Thread Group. A run whose rate was not held is `INCONCLUSIVE`.

### Changed
- Newer libraries in the web interface, the API, the worker and the generator.

### Fixed
- **A webhook receiver that was away for ten seconds was cut off**, and missed what
  happened. Events are now kept for three days, and sent in order.
- Events were lost while Redis was away.
- Signing in and out with a password was not in the audit log.
- `distribution` in `plimsoll.yaml` was read and ignored: every generator sent every row.

### Upgrading
- Let runs finish first. Migrations 0023 to 0025 run by themselves and delete nothing.
  Webhook events from the minutes of the upgrade itself are in the audit log and may not be
  sent.
- Point generator pools at `plimsoll-generator:0.1.5`. An older one does not say how it was,
  nor how many users it had, and is refused for a test that shares out data or asks for a
  rate.
- `x-plimsoll-delivery` is now the number of the delivery. It was the subscription's.
- A run that passed on a generator that is too small may now be inconclusive. Use more
  generators, or a higher `cpuLimit` in the pool. Whatever reads `slaResult` meets a fourth
  word. Upgrade the `plimsoll` command too: an older one exits 1 if a limit was broken.
- **A test with a ramp-up may pass or fail differently.** Its figures no longer have the
  climb in them: response times are often higher, throughput always, and errors made
  during the climb break no limit. Look at one run before you rely on a tight limit. A
  baseline from an older version still works, compared over the whole run; choose a new
  one to compare the steady parts.
- The table (CSV) has rows for both, told apart by a last column, `Measured`.
- A receiver that answers 401, 403, 404 or a redirect is asked again. It was given up on.
- **A manifest is now read at every start, and what it says must be known.** A misspelt
  setting, a declared file that is not there, or a promise about data that cannot be kept
  stops a test that ran before. Validate your tests after the upgrade.
- A plan's property called `schedule` is now Plimsoll's to set, as `threads` is.

## 0.1.4 (2026-12-26)

### Fixed
- **Results could be lost with two workers**, which is the chart's default, and nothing
  said so. Until you upgrade, run one: `--set worker.replicas=1`.
- Throughput of short runs read too low, and of rare transactions too high.
- InfluxDB could be sent one request more than there was.
- A deleted test could still be started.

### Added
- Each run can connect only to what its organisation permits, enforced by the network.
- Baselines: compare every run with one you were happy with, and fail a worse one.
- Reports as PDF or HTML. Notifications to Slack, Teams and email.
- Copy a test. Results as CSV, for a spreadsheet.
- Schedules: a test runs by itself, once or again and again, in your time zone.
- Limits for a project and for the organisation: targets, users at once, longest test. One
  button stops every run.
- Prometheus alerts and a Grafana dashboard for Plimsoll itself.

### Upgrading
- Let runs finish first. Migrations 0017 to 0022 run by themselves and delete nothing.
- Upgrade the chart together with the images, and without `--reuse-values`: the worker
  needs a new permission, and the chart has new settings.
- Kubernetes: set `generators.objectStoreEgress`, also where `generators.egress` covered
  the object store until now. Generators cannot fetch their plan without it.
- A plan with a plugin, a program to start or another plan to load is refused until an
  administrator permits that element by name, under Targets and secrets.
- A redirect to a host that only `.example.com` covers is refused. Permit it by name.
- Docker: the host's kernel needs `iptables`, or no run starts.
- Point generator pools at `plimsoll-generator:0.1.4`. With an older one, a run cannot
  tell when measurements are missing.

## 0.1.3 (2026-12-25)
- Any PostgreSQL from 15 on; storage on Azure and Google; results to InfluxDB; Jenkins
  examples; a run stops itself when its target keeps failing; secrets kept out of logs.

## 0.1.2 (2026-12-24)
- A page for API keys, and a warning before one expires.

## 0.1.1 (2026-12-24)
- Fixed: a run could hang while starting. Added: the `plimsoll` command for pipelines.

## 0.1.0 (2026-12-23)
- The first release.
