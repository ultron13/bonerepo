"use client";

import { useEffect, useRef, useState } from "react";

import { apiBase, onSession, readToken, refreshSession } from "./api";
import type { LiveEvent, MetricEvent, RunStatus } from "./types";

export interface LiveWindow {
  transaction: string;
  windowStart: string;
  count: number;
  errorCount: number;
  p50: number;
  p95: number;
}

/**
 * One run's live events.
 *
 * A window may be announced more than once -- samples belonging to it can be
 * read after it was drained -- and each announcement carries the running total
 * for that window rather than an increment. So windows are keyed on
 * (transaction, windowStart) and replaced, never accumulated: adding them would
 * double-count, and the dashboard would disagree with the results endpoint.
 */
export function useLiveRun(runId: string, active: boolean) {
  const [windows, setWindows] = useState<Map<string, LiveWindow>>(new Map());
  const [status, setStatus] = useState<RunStatus | null>(null);
  const socket = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (!active) return;
    let closed = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let waiting: (() => void) | undefined;

    const open = () => {
      const connection = new WebSocket(`${apiBase().replace(/^http/, "ws")}/ws/runs/${runId}`);
      socket.current = connection;
      // Said rather than put in the address, where every access log on the way
      // would keep a copy.
      connection.onopen = () =>
        connection.send(JSON.stringify({ type: "auth", token: readToken() }));
      connection.onclose = (event) => {
        // 1000 is the server saying the run is over. 4401 is a token that aged
        // out. Anything else is a network, and networks come back.
        if (closed || event.code === 1000 || event.code === 4404) return;
        retry = setTimeout(() => {
          if (event.code !== 4401) return open();
          void refreshSession().then((alive) => {
            if (closed) return;
            if (alive) return open();
            // Until somebody has signed in again, in this tab or beside it.
            waiting = onSession(() => {
              if (!readToken()) return;
              waiting?.();
              open();
            });
          });
        }, 2_000);
      };
      connection.onmessage = receive;
    };

    const receive = (message: MessageEvent) => {
      const event = JSON.parse(message.data as string) as LiveEvent;
      if (event.type === "run.status") {
        setStatus(event.status);
        return;
      }
      const metric = event as MetricEvent;
      setWindows((previous) => {
        const next = new Map(previous);
        next.set(`${metric.transaction} ${metric.windowStart}`, {
          transaction: metric.transaction,
          windowStart: metric.windowStart,
          count: Number(metric.count),
          errorCount: Number(metric.errorCount),
          p50: Number(metric.p50),
          p95: Number(metric.p95),
        });
        return next;
      });
    };

    open();
    return () => {
      closed = true;
      clearTimeout(retry);
      waiting?.();
      socket.current?.close();
    };
  }, [runId, active]);

  return { windows: [...windows.values()], status };
}
