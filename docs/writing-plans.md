# Writing a plan

For somebody who knows what they want to find out, and has not written many plans for
JMeter. It takes you from one request to people who sign in and buy something.

The three plans are in [`examples/plans`](../examples/plans). Copy that directory into your
repository and change it: that is quicker than starting from nothing. Each of them is run
by our tests, in the way described here, and Plimsoll has no
[advice](architecture/07-script-repos.md#advice-about-a-plan) about any of them.

| Plan | Copy it for |
| --- | --- |
| [`first.jmx`](../examples/plans/perf/first.jmx) | One page or one call |
| [`journey.jmx`](../examples/plans/perf/journey.jmx) | People who sign in and do several things |
| [`rate.jmx`](../examples/plans/perf/rate.jmx) | So many a second, whatever the service does |

Open them with JMeter 5.6.3, on your own machine. Its window is for writing plans. Never
send load from it: it is slow, and you would measure that.

## The first plan

`first.jmx` asks for one page. Five things in it make the difference between a number and a
number you can believe.

| Element | What it is for |
| --- | --- |
| **HTTP Request Defaults** | Where the service is, once. And a *response timeout*: without one a request that never gets an answer is in no result, and its user asks for nothing more. A run whose users still wait half a minute after its end fails, whatever its limits say |
| **Thread Group** | How many users. It says `${__P(threads,1)}`, `${__P(rampup,1)}` and `${__P(duration,60)}`, and the loop count is *Infinite* |
| **HTTP Request** | What is asked for. Its name is what you will see in the results. With the redirects it follows and the resources it fetches it is one request, as long as all of them took |
| **Response Assertion** | A word that only the right answer has. An error page that arrives with status 200 is otherwise a success, and often a fast one |
| **Uniform Random Timer** | People read before they click. This one waits between one and three seconds |

**`${__P(threads,1)}` means: whatever I am told, or 1.** Plimsoll tells the plan how many
users, how fast they come and for how long, from what the test says. A plan with a number of
its own there would ignore the test, and is refused.

## Try it before any load

On your own machine, against something that is yours:

```bash
jmeter -n -t perf/first.jmx -JAPI_HOST=localhost -Jthreads=2 -Jduration=20 -l /tmp/first.jtl
```

With `make dev` running, that is our demo shop at port 8080. The port and `http` are in HTTP
Request Defaults: change them there for your own service.

In Plimsoll, on the test's page:

1. **Look for problems** reads the plan and sends nothing. It says what would stop a run,
   and what would spoil its numbers.
2. **Check the plan** sends one user through it once. You see each request, its answer, and
   what an assertion expected.

Do the second after every change. A hundred users with a wrong password measure how fast a
service says no.

## Where it goes, and secrets

The plans say `${API_HOST}`, and at the top of the plan `API_HOST` is `${__P(API_HOST,)}`.
Store a variable of that name under **Targets and secrets**, and permit the host there.
Then one plan serves every environment.

A password or a key goes the same way: a stored variable, a line at the top of the plan, and
its name in [`plimsoll.yaml`](../examples/plans/perf/plimsoll.yaml). Never the value itself:
the plan is in Git, and Git forgets nothing.

## People who sign in

`journey.jmx` adds what a real visit needs.

**An account for each user.** A *CSV Data Set* reads `data/accounts.csv`. In
`plimsoll.yaml` the file is `unique`, so no two users ever have the same account, on however
many machines they run. The file needs at least as many rows as the test has users, or the
test does not start. Use accounts that exist only for tests: the file is in Git too.

**Sign in once.** The request is in a *Once Only Controller*, so each user does it at the
beginning and not at every turn. Do people sign in for each order? Then take it out of
there. The plan should do what they do.

**Carry on what the service gave.** The answer to signing in has a token, and the next
request has to send it. A *JSON Extractor* keeps it: `$.token` becomes `${TOKEN}`. Its
default is `NO_TOKEN`, so when signing in fails, the check run shows that word in the next
request, and you know where to look. A plan with yesterday's token pasted into it works
until tomorrow.

**A name for the whole.** "Buy something" is a *Transaction Controller* around two requests.
The results have it beside them, so you can set a limit on what a customer waits for. Leave
*Include duration of timer* unticked. JMeter takes a plan that does not say for one that
ticks it, and three seconds of reading would then be counted as three seconds of waiting. *Look
for problems* says so if yours does.

## How many users

Two ways to ask, and they answer different questions.

**So many people at once.** Each goes round: a request, a pause, and again. What they send
follows from it:

> requests a second = users ÷ (seconds to answer + seconds of pause)

`first.jmx` pauses for two seconds on average. A hundred users who are answered in 0.1
seconds send about 48 a second. Turned round: for 200 a second you need about 420 users.
Without the pause, the same hundred would send up to 1,000 a second, and it would say
nothing about a hundred people.

**So many a second.** `rate.jmx` has an *Open Model Thread Group*, and its schedule is
`${__P(schedule)}`. On the test, choose the kind of load and give the rate. New visitors come
whether or not the earlier ones were answered, as they do in life. Use it to find where a
service breaks, and when you know the traffic from your logs. When a service stalls, a fixed
number of users stops asking too, and hides most of it.

`rate.jmx` has no timer, and needs none.

## Names

- **One name for one kind of request.** `Order`, not `Order ${orderId}`: each would be a
  transaction with a single sample, and no percentile means anything.
- **A name of its own for each.** Two different requests both called `HTTP Request` are
  reported as one, and the fast one hides the slow one.
- **Keep them.** A limit and a comparison with an earlier run both go by the name.

## Before you rely on it

- [ ] *Look for problems* has nothing to say, or you know why you disagree
- [ ] *Check the plan* passes, and you have read the answers: are they what a customer gets?
- [ ] The rate in a short run is the one you worked out above
- [ ] The test has a limit. Without one, every run that ends is a pass
- [ ] Enough different data. A thousand users who ask for the same product measure the cache
- [ ] You ran it twice, and the two agree

## When something looks wrong

| What you see | What it often is |
| --- | --- |
| Everything fails with 401 | Signing in failed, or its token is not sent. The check run shows which |
| Everything succeeds, and too fast | An error page, a redirect to sign in, or a cache. Read an answer in the check run |
| A transaction takes seconds, its requests do not | Its controller counts the pauses: *Include duration of timer* |
| Fewer requests than you worked out | The service is slower than you assumed. Users wait for it |
| `INCONCLUSIVE`, the generators were short of processor | Fewer users for each generator, or fewer listeners and scripts in the plan |
| `INCONCLUSIVE`, the load ended early or there were fewer users | Users stop at an error, a data file ran out, or the loop count is not infinite |
| `INCONCLUSIVE`, nothing came back for some time | The service hung, and answered later. The chart has the gap. A throughput limit turns it into a `FAIL` |
| `INCONCLUSIVE`, there are no results of the end | The load was over before its time, or the disk of a generator was full |
| "Everybody got an answer" is broken | The service stopped answering some or all, and the plan has no response timeout |
| The test does not start | *Look for problems* lists every reason at once |

More: [data files](architecture/07-script-repos.md#data-files),
[the manifest](architecture/07-script-repos.md#the-manifest-plimsollyaml),
[kinds of load](architecture/02-execution-plane.md#workload-model),
[running it in a pipeline](cli.md).
