# plimsoll

Starts a load test from a pipeline, waits for it, and exits with what it found.

```bash
export PLIMSOLL_URL=https://plimsoll.example.com PLIMSOLL_API_KEY=plim_live_...
plimsoll test run "SHOP/Checkout" --wait --junit results/plimsoll.xml
```

[The guide](../../docs/cli.md) covers installing it, exit codes, and pipelines.
