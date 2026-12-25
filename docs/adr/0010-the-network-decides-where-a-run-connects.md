# ADR-0010 — The network decides where a run connects

**Status:** Accepted · **Date:** 2026-12-25 · **Builds on**
[ADR-0007](0007-target-policy-rejects-by-default.md)

## Context

The target policy reads the hosts out of a plan and refuses one that is not
permitted. That gives a clear answer early. It cannot be the boundary: a plan is a
program, and reading a program does not tell you where it will connect.

The network was a boundary for the installation and not for a run. On Kubernetes every
generator had the operator's list of ranges. On Docker they shared one bridge.

## Decision

**Each run's generators can connect to what its organisation permits, and to nothing
else.** The limits are made before the run is told to start. If they cannot be, it
does not start.

That is: the hosts its plan names, the organisation's other exact names and networks,
the API, the object store and the resolver. Names are looked up again every two seconds
while it runs, because a load balancer under load moves. Addresses are added and never
taken away.

- **Kubernetes:** one NetworkPolicy for each run, holding the part of
  `generators.egress` that its organisation permits. The chart's own policy no longer
  opens those ranges to everybody.
- **Docker:** a small container beside each generator shares its network and holds the
  one right that matters, to change that network's rules. The generator has no such
  right, whatever runs in it. It is the worker's own image, never the pool's.

**A plan may only be made of elements we know, or an administrator has named.** Both
gates check it. Scripts and database elements are known: they need no permission,
because the network now holds them.

## Consequences

- A redirect to a host that only a suffix such as `.example.com` covers is refused by
  the network. Permit the host by name.
- An address can be new to the generator for up to two seconds before it is let
  through. For a target with very many addresses, permit its network.
- Inside a cluster, a Service's traffic arrives at its pods' addresses, so those have
  to be permitted as a network.
- Two sites on one shared address, as on a CDN, are one to a network.
- Docker needs `iptables` support in its kernel. `PLIMSOLL_GENERATOR_NETWORK_LIMITS=false`
  runs without, in development only.
- A second engine whose tests are programs is now possible
  ([ADR-0009](0009-k6-as-the-second-engine.md)).

**Rejected: a proxy** that all traffic goes through. It would have to carry the load
being measured, and would be what is measured.

**Rejected: fixing the addresses at the start.** It is simpler, and it tests a load
balancer as it was before it grew.
