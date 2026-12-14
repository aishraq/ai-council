import type { Speaker } from "@/lib/api";
import { useCouncil } from "@/lib/council-store";
import { cn } from "@/lib/utils";
import type { FC } from "react";
import { ModelDot } from "./model-message";

const OPTIONS: { label: string; targets: Speaker[] }[] = [
  { label: "Both", targets: ["claude", "gpt"] },
  { label: "Claude", targets: ["claude"] },
  { label: "GPT", targets: ["gpt"] },
];

const same = (a: Speaker[], b: Speaker[]) => a.length === b.length && a.every((x) => b.includes(x));

/** Chooses who answers. A leading @gpt / @claude / @both in the message overrides it once. */
export const TargetPicker: FC = () => {
  const targets = useCouncil((s) => s.targets);
  const setTargets = useCouncil((s) => s.setTargets);

  return (
    <div
      role="radiogroup"
      aria-label="Who should answer"
      className="bg-muted/60 flex items-center gap-0.5 rounded-full p-0.5 text-xs"
    >
      {OPTIONS.map((opt) => {
        const active = same(opt.targets, targets);
        return (
          <button
            key={opt.label}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => setTargets(opt.targets)}
            className={cn(
              "flex h-6 items-center gap-1.5 rounded-full px-2.5 font-medium transition-colors",
              active
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {opt.targets.map((t) => (
              <ModelDot key={t} author={t} className="size-1.5" />
            ))}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
};
