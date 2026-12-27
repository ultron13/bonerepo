import { Card } from "@/components/ui";
import type { Advice } from "@/lib/types";

/** What makes a plan measure less than it seems to. It never stops a run. */
export function PlanAdvice({ title, items }: { title: string; items: Advice[] }) {
  if (items.length === 0) return null;
  return (
    <Card title={title}>
      <ul className="list-disc space-y-2 pl-5 text-sm text-slate-300">
        {items.map((item, index) => (
          <li key={index}>{item.message}</li>
        ))}
      </ul>
    </Card>
  );
}
