import type { ReactNode } from "react";

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-line bg-surface">
      {title ? (
        <h2 className="border-b border-line px-4 py-3 text-sm font-semibold tracking-wide text-slate-300">
          {title}
        </h2>
      ) : null}
      <div className="p-4">{children}</div>
    </section>
  );
}

const VERDICT_STYLE: Record<string, string> = {
  PASS: "border-pass/40 bg-pass/10 text-pass",
  COMPLETED: "border-pass/40 bg-pass/10 text-pass",
  WARNING: "border-warn/40 bg-warn/10 text-warn",
  INCONCLUSIVE: "border-warn/40 bg-warn/10 text-warn",
  SKIPPED: "border-line bg-line/40 text-muted",
  FAIL: "border-fail/40 bg-fail/10 text-fail",
  FAILED: "border-fail/40 bg-fail/10 text-fail",
  CANCELLED: "border-line bg-line/40 text-muted",
  RUNNING: "border-accent/40 bg-accent/10 text-accent",
};

/**
 * Status never travels by colour alone: the label is always present, so the
 * meaning survives a monochrome screen, a printed report, and anyone who does
 * not distinguish red from green.
 */
export function Status({ value }: { value: string }) {
  const style = VERDICT_STYLE[value] ?? "border-line bg-line/40 text-slate-300";
  return (
    <span
      className={`inline-flex items-center rounded-sm border px-2 py-0.5 font-mono text-xs ${style}`}
    >
      {value}
    </span>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <div className="text-xs uppercase tracking-wide text-muted">{label}</div>
      <div className="mt-0.5 font-mono text-sm text-slate-200">{children}</div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-sm text-muted">{children}</p>;
}

/** A table as wide as it must be. On a phone it moves sideways in a box of its own, and
 * the page stays where it is. */
export function Wide({ children }: { children: ReactNode }) {
  return <div className="overflow-x-auto">{children}</div>;
}

/** Whose numbers they are, in the first cell of a row. It stays while the rest moves under
 * it, and a long name takes more lines, not more room. The edge is there so that a number
 * half under it is not read as a smaller one. */
export const ROW_NAME =
  "sticky left-0 min-w-28 bg-surface wrap-anywhere after:absolute after:inset-y-0 " +
  "after:left-full after:w-8 after:border-l after:border-line after:bg-linear-to-r " +
  "after:from-surface after:from-50% sm:after:hidden [&+*]:pl-8 sm:[&+*]:pl-4";
/** A number is never broken over two lines, and never touches the one before it. */
export const NUMBER = "pl-3 text-right whitespace-nowrap sm:pl-4";
