"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

import { Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api } from "@/lib/api";
import type { PinnedRule, RunTimeline, TimelinePoint } from "@/lib/types";

/** Told apart by people who do not see all colours alike, on this background. */
const COLOURS = ["#338ced", "#e76624", "#00a888"];
const HEIGHT = 150;
const LEFT = 52;
const RIGHT = 8;
const TOP = 8;
const BOTTOM = 20;

interface Line {
  name: string;
  read: (point: TimelinePoint) => number | null;
}

interface Drawn {
  title: string;
  lines: Line[];
  write: (value: number) => string;
  /** What a limit allows, when there is one to hold the lines against. */
  limit?: number;
}

const ms = (value: number) =>
  value >= 10_000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;
const percent = (value: number) => {
  const shown = value * 100;
  return `${shown === 0 || shown >= 10 ? shown.toFixed(0) : shown.toFixed(1)}%`;
};
const rate = (value: number) => (value >= 100 ? value.toFixed(0) : value.toFixed(1));

/** Round figures up the side, from nought, so that a small change is not a cliff. */
function ticks(most: number): number[] {
  if (most <= 0) return [0, 1];
  const rough = most / 3;
  const unit = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * unit).find((n) => n >= rough) ?? 10 * unit;
  const found = [0];
  while ((found.at(-1) ?? 0) < most) found.push(Number((found.length * step).toPrecision(6)));
  return found;
}

/** A line stops where nothing came back, and one point alone is a dot. */
function pieces(points: TimelinePoint[], read: Line["read"]): [number, number][][] {
  const found: [number, number][][] = [[]];
  points.forEach((point, index) => {
    const value = read(point);
    if (value === null) found.push([]);
    else found.at(-1)?.push([index, value]);
  });
  return found.filter((piece) => piece.length > 0);
}

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!box.current) return;
    const watch = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  return [box, width];
}

function Chart({
  drawn,
  points,
  at,
  onLook,
  steady,
  clock,
}: {
  drawn: Drawn;
  points: TimelinePoint[];
  /** Which moment is looked at, in all charts together. */
  at: number | null;
  onLook: (index: number | null) => void;
  /** Where all users were running. */
  steady: number | null;
  clock: (at: string) => string;
}) {
  const [box, width] = useWidth();
  const values = points.flatMap((point) => drawn.lines.map((line) => line.read(point) ?? 0));
  const most = Math.max(...values, 0);
  // A limit that is far above everything would press the lines flat.
  const limit = drawn.limit !== undefined && drawn.limit <= most * 3 ? drawn.limit : undefined;
  const marks = ticks(Math.max(most, limit ?? 0));
  const top = marks.at(-1) ?? 1;
  const inner = Math.max(width - LEFT - RIGHT, 1);
  const x = (index: number) =>
    LEFT + (points.length > 1 ? (index / (points.length - 1)) * inner : inner / 2);
  const y = (value: number) => TOP + (1 - value / top) * (HEIGHT - TOP - BOTTOM);
  const looked = points[at ?? points.length - 1];

  const find = (event: PointerEvent<SVGSVGElement>) => {
    const from = event.clientX - event.currentTarget.getBoundingClientRect().left - LEFT;
    const index = Math.round((from / inner) * (points.length - 1));
    onLook(Math.min(Math.max(index, 0), points.length - 1));
  };
  const step = (event: KeyboardEvent) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (event.key === "Escape") onLook(null);
    if (!by) return;
    event.preventDefault();
    onLook(Math.min(Math.max((at ?? points.length - 1) + by, 0), points.length - 1));
  };
  const labels = [0, Math.floor((points.length - 1) / 2), points.length - 1].filter(
    (index, place, all) => all.indexOf(index) === place,
  );

  return (
    <figure ref={box} className="min-w-0">
      <figcaption className="mb-1 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs">
        <span className="text-sm font-semibold text-slate-200">{drawn.title}</span>
        {drawn.lines.map((line, index) => {
          const value = looked ? line.read(looked) : null;
          return (
            <span key={line.name} className="flex items-baseline gap-1.5 text-muted">
              {drawn.lines.length > 1 ? (
                <span
                  aria-hidden
                  className="inline-block h-0.5 w-3 self-center"
                  style={{ background: COLOURS[index] }}
                />
              ) : null}
              {line.name}
              <span className="font-mono text-slate-100">
                {value === null ? "—" : drawn.write(value)}
              </span>
            </span>
          );
        })}
      </figcaption>
      {width > 0 ? (
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          tabIndex={0}
          aria-label={`${drawn.title} over the run. The most was ${drawn.write(most)}. Arrow keys move through it; the table below has every figure.`}
          className="block touch-pan-y outline-hidden focus-visible:ring-1 focus-visible:ring-accent"
          onPointerMove={find}
          onPointerDown={find}
          onPointerLeave={() => onLook(null)}
          onKeyDown={step}
          onBlur={() => onLook(null)}
        >
          {marks.map((mark) => (
            <g key={mark}>
              <line
                x1={LEFT}
                x2={width - RIGHT}
                y1={y(mark)}
                y2={y(mark)}
                className={mark === 0 ? "stroke-muted/60" : "stroke-line"}
              />
              <text
                x={LEFT - 6}
                y={y(mark) + 3.5}
                textAnchor="end"
                className="fill-muted text-[10px] tabular-nums"
              >
                {drawn.write(mark)}
              </text>
            </g>
          ))}
          {labels.map((index, place) => (
            <text
              key={index}
              x={x(index)}
              y={HEIGHT - 5}
              textAnchor={labels.length === 1 || place === 1 ? "middle" : place ? "end" : "start"}
              className="fill-muted text-[10px] tabular-nums"
            >
              {clock(points[index].at)}
            </text>
          ))}
          {steady !== null && steady > 0 ? (
            <line
              x1={x(steady)}
              x2={x(steady)}
              y1={TOP}
              y2={HEIGHT - BOTTOM}
              className="stroke-muted/60"
            />
          ) : null}
          {limit !== undefined ? (
            <g>
              <line
                x1={LEFT}
                x2={width - RIGHT}
                y1={y(limit)}
                y2={y(limit)}
                strokeWidth={1.5}
                strokeDasharray="6 4"
                className="stroke-slate-300"
              />
              <text
                x={width - RIGHT}
                y={y(limit) - 4}
                textAnchor="end"
                className="fill-slate-300 text-[10px]"
              >
                p95 limit {drawn.write(limit)}
              </text>
            </g>
          ) : null}
          {drawn.lines.map((line, index) =>
            pieces(points, line.read).map((piece) =>
              piece.length === 1 ? (
                <circle
                  key={`${line.name}-${piece[0][0]}`}
                  cx={x(piece[0][0])}
                  cy={y(piece[0][1])}
                  r={2}
                  fill={COLOURS[index]}
                />
              ) : (
                <polyline
                  key={`${line.name}-${piece[0][0]}`}
                  points={piece.map(([place, value]) => `${x(place)},${y(value)}`).join(" ")}
                  fill="none"
                  stroke={COLOURS[index]}
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              ),
            ),
          )}
          {at !== null && looked ? (
            <g>
              <line
                x1={x(at)}
                x2={x(at)}
                y1={TOP}
                y2={HEIGHT - BOTTOM}
                className="stroke-slate-300"
              />
              {drawn.lines.map((line, index) => {
                const value = line.read(looked);
                return value === null ? null : (
                  <circle
                    key={line.name}
                    cx={x(at)}
                    cy={y(value)}
                    r={4}
                    fill={COLOURS[index]}
                    strokeWidth={2}
                    className="stroke-surface"
                  />
                );
              })}
            </g>
          ) : null}
        </svg>
      ) : (
        <div style={{ height: HEIGHT }} />
      )}
    </figure>
  );
}

function long(seconds: number): string {
  if (seconds < 60) return `${seconds} seconds`;
  const minutes = seconds / 60;
  return minutes === 1 ? "minute" : minutes === 60 ? "hour" : `${minutes} minutes`;
}

/** The lowest limit on the 95th percentile of what is drawn, in milliseconds. */
function p95Limit(rules: PinnedRule[], transaction: string): number | undefined {
  const found = rules
    .filter(
      (rule) =>
        rule.enabled !== false &&
        rule.metric === "p95" &&
        (rule.entity ?? "") === transaction &&
        ["lt", "lte"].includes(rule.operator),
    )
    .map((rule) => (rule.unit?.trim() === "s" ? rule.threshold * 1000 : rule.threshold));
  return found.length > 0 ? Math.min(...found) : undefined;
}

/** How a run went: the same charts while it goes on and afterwards. */
export function Charts({
  runId,
  status,
  running,
  steadyFrom,
  rules,
}: {
  runId: string;
  status?: string;
  running: boolean;
  steadyFrom?: string;
  rules: PinnedRule[];
}) {
  const [transaction, setTransaction] = useState("");
  const [at, setAt] = useState<number | null>(null);
  const asked = useQuery({
    queryKey: ["timeline", runId, status, transaction],
    queryFn: () =>
      api.get<RunTimeline>(
        `/api/v1/runs/${runId}/timeline${
          transaction ? `?transaction=${encodeURIComponent(transaction)}` : ""
        }`,
      ),
    // What is there comes back whole each time, so a page that was closed, or a
    // connection that was lost, has missed nothing.
    refetchInterval: running ? 5_000 : false,
    placeholderData: (before) => before,
  });
  const said = asked.data;
  const points = said?.points ?? [];
  const looked = at === null ? null : Math.min(at, points.length - 1);
  const clock = (moment: string) =>
    new Date(moment).toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      ...(said && said.stepSeconds < 60 ? { second: "2-digit" } : {}),
    });
  const steady = steadyFrom
    ? points.findIndex((point) => new Date(point.at) >= new Date(steadyFrom))
    : -1;

  const drawn: Drawn[] = [
    {
      title: "Response time",
      lines: [
        { name: "p50", read: (point) => point.p50 },
        { name: "p95", read: (point) => point.p95 },
        { name: "p99", read: (point) => point.p99 },
      ],
      write: ms,
      limit: p95Limit(rules, transaction),
    },
    {
      title: "Errors",
      lines: [{ name: "of requests", read: (point) => point.errorRate }],
      write: percent,
    },
    {
      title: "Throughput",
      lines: [{ name: "a second", read: (point) => point.throughput }],
      write: rate,
    },
    {
      title: "Active users",
      lines: [{ name: "running", read: (point) => point.users }],
      write: (value) => value.toLocaleString(),
    },
  ];
  const shown = drawn.filter(
    (item) =>
      item.title !== "Active users" || points.some((point) => item.lines[0].read(point) !== null),
  );

  return (
    <Card title="Over time">
      {asked.isError && !said ? (
        <p role="alert" className="text-sm text-fail">
          {asked.error.message}
        </p>
      ) : points.length === 0 ? (
        <Empty>
          {asked.isPending
            ? "Reading…"
            : running
              ? "The first figures come after about twenty seconds."
              : "Nothing was kept of how this run went."}
        </Empty>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="w-full max-w-xs">
              <Select
                label="Show"
                value={transaction}
                onChange={setTransaction}
                options={[
                  { value: "", label: "All requests" },
                  ...(said?.transactions ?? []).map((name) => ({ value: name, label: name })),
                ]}
              />
            </div>
            <p className="font-mono text-sm text-slate-200" aria-live="off">
              {looked === null
                ? `${running ? "Latest" : "At the end"}, ${clock(points[points.length - 1].at)}`
                : clock(points[looked].at)}
            </p>
          </div>
          <div
            className={`grid gap-x-8 gap-y-6 md:grid-cols-2 ${asked.isPlaceholderData ? "opacity-60" : ""}`}
          >
            {shown.map((item) => (
              <Chart
                key={item.title}
                drawn={item}
                points={points}
                at={looked}
                onLook={setAt}
                steady={steady >= 0 ? steady : null}
                clock={clock}
              />
            ))}
          </div>
          <p className="text-xs text-muted">
            One point for every {long(said?.stepSeconds ?? 0)}. Each percentile is read once from
            every request in that time. A line stops where nothing came back.
            {steady > 0 ? " The upright line is where all users were running." : ""}
          </p>
          <details className="text-sm">
            <summary className="cursor-pointer text-accent">The same as a table</summary>
            <div className="mt-3 max-h-80 overflow-auto">
              <table aria-label="Over time" className="w-full font-mono text-xs tabular-nums">
                <thead className="sticky top-0 bg-surface">
                  <tr className="text-left uppercase tracking-wide text-muted">
                    <th className="pb-2">Time</th>
                    <th className="pb-2 text-right">Requests</th>
                    {shown.flatMap((item) =>
                      item.lines.map((line) => (
                        <th key={item.title + line.name} className="pb-2 pl-3 text-right">
                          {item.lines.length > 1 ? line.name : item.title}
                        </th>
                      )),
                    )}
                  </tr>
                </thead>
                <tbody>
                  {points.map((point) => (
                    <tr key={point.at} className="border-t border-line">
                      <td className="py-1">{clock(point.at)}</td>
                      <td className="py-1 text-right">{point.requests}</td>
                      {shown.flatMap((item) =>
                        item.lines.map((line) => {
                          const value = line.read(point);
                          return (
                            <td key={item.title + line.name} className="py-1 pl-3 text-right">
                              {value === null ? "—" : item.write(value)}
                            </td>
                          );
                        }),
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </div>
      )}
    </Card>
  );
}
