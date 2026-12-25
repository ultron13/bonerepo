# Results in Grafana and other tools

Plimsoll keeps every result itself. It can also send them to InfluxDB while a test
runs, for a Grafana dashboard beside your other ones.

## Setting it up

1. An administrator opens **Send results** and adds the address InfluxDB takes
   writes at. It is the same one JMeter's own listener uses:

   | | Address | Token |
   | --- | --- | --- |
   | InfluxDB 2, InfluxDB Cloud | `https://influx.example.com/api/v2/write?org=team&bucket=jmeter` | An API token that may write to the bucket |
   | InfluxDB 1.8 or later | `https://influx.example.com/write?db=jmeter` | `user:password` |

   Plimsoll writes to it at once, and refuses it if that does not work.
2. In Grafana, add InfluxDB as a data source with the query language **InfluxQL**.
   For InfluxDB 2, the database is the bucket's name, and the token goes in a
   custom header, `Authorization`, with the value `Token <token>`.
3. Import [`examples/grafana/plimsoll.json`](../examples/grafana/plimsoll.json).

To see it working first, in a clone of Plimsoll: `make dev`, then `make grafana`,
then run a test and open <http://localhost:3001/d/plimsoll-runs>.

Runs from before a destination was added are not sent.

## An InfluxDB on your own network

By default results only go to public `https` addresses, so that nobody can use
Plimsoll to reach into the network it runs in. If your InfluxDB is on that network,
set `PLIMSOLL_RESULT_EXPORT_ALLOW_PRIVATE_ADDRESSES=true` for both the API and the
worker (`config.resultExportAllowPrivateAddresses` in the chart). That also allows plain `http`. Do it only where every organisation on the
installation is yours.

## Why not JMeter's Backend Listener

A plan that has one still runs, and its listener still sends. But:

- **Its percentiles are wrong as soon as there are two generators.** Each sends
  the percentiles of what it alone saw, and those cannot be put together again.
- Generators write over each other's points, because nothing in them says which
  generator they came from.
- It needs the database's token in every generator, and a way out to it.
- When the database is slow, JMeter waits for it, and the load drops.
- A listener that needs a plugin the generator image does not have sends nothing.
  Only `jmeter.log` says so.

What Plimsoll sends is merged from all generators first. Take the listener out of
the plan when you add a destination, or the two will be mixed on one dashboard.

## What is sent

The measurement, tags and fields are the ones JMeter uses, so a dashboard made for
JMeter finds most of what it looks for.

- `jmeter`, every 5 seconds for each transaction and for `all`: `count`,
  `countError`, `avg`, `min`, `max`, `pct50.0`, `pct90.0`, `pct95.0`, `pct99.0`, in
  milliseconds. Tags: `application` (the test), `project`, `run`, `transaction`,
  `statut`.
- `events`: when each run started and how it ended.

Two things differ. Percentiles are only on `statut = 'all'`, and not on `ok`, which
many JMeter dashboards read. And there are no thread counts.

A percentile is of one transaction in one 5-second window. Do not average them: the
dashboard above shows the worst in each step. The run's own percentile is in
Plimsoll.

## Azure, Elasticsearch, Datadog and others

Not yet sent to directly. [Telegraf](https://docs.influxdata.com/telegraf/) can
receive what Plimsoll sends, with its `influxdb_v2_listener` input, and pass it to
those. We have not tested that. Sending OpenTelemetry, which most of them take, is
the next step planned.
