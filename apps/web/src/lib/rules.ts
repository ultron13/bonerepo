import type { SlaRule } from "./types";

/**
 * Limits, in the words the results use for them.
 *
 * What a unit may be is the API's decision (`performance_tests.py`), and it
 * refuses the rest. This is what the form offers.
 */
export const METRICS = [
  { value: "p95", label: "95th percentile (p95)", short: "p95", units: ["ms", "s"] },
  { value: "p99", label: "99th percentile (p99)", short: "p99", units: ["ms", "s"] },
  { value: "p90", label: "90th percentile (p90)", short: "p90", units: ["ms", "s"] },
  { value: "p50", label: "Median (p50)", short: "p50", units: ["ms", "s"] },
  { value: "avg", label: "Average response time", short: "Average", units: ["ms", "s"] },
  { value: "error_rate", label: "Error rate", short: "Error rate", units: ["%", "ratio"] },
  { value: "throughput", label: "Throughput", short: "Throughput", units: ["rps", "rpm"] },
];

export const OPERATORS = [
  { value: "lt", label: "under" },
  { value: "lte", label: "at most" },
  { value: "gt", label: "over" },
  { value: "gte", label: "at least" },
];

/** Where a new limit starts. 1000 is a limit in milliseconds and nonsense in per cent. */
export function startingAt(metric: string): string {
  return { error_rate: "1", throughput: "10" }[metric] ?? "1000";
}

/** With none written, the API reads the unit the metric is measured in. */
const UNWRITTEN: Record<string, string> = { error_rate: "ratio", throughput: "rps" };

export function unitOf(rule: Pick<SlaRule, "metric" | "unit">): string {
  return rule.unit || (UNWRITTEN[rule.metric] ?? "ms");
}

/** What it is called when nobody names it: "p95 under 1000ms". */
export function describe(
  rule: Pick<SlaRule, "metric" | "operator" | "unit" | "entity"> & { threshold: number | string },
): string {
  const metric = METRICS.find((item) => item.value === rule.metric)?.short ?? rule.metric;
  const operator = OPERATORS.find((item) => item.value === rule.operator)?.label ?? rule.operator;
  const unit = unitOf(rule) === "ratio" ? "" : unitOf(rule);
  const limit = `${metric} ${operator} ${rule.threshold}${unit}`;
  return rule.entity ? `${rule.entity}: ${limit}` : limit;
}
