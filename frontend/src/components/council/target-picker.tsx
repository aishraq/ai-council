import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Mode, Speaker } from "@/lib/api";
import { useCouncil } from "@/lib/council-store";
import { cn } from "@/lib/utils";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { BookOpenIcon, ChevronDownIcon, GavelIcon, GlobeIcon, LightbulbIcon, MessagesSquareIcon, UsersIcon } from "lucide-react";
import type { FC } from "react";
import { ModelDot } from "./model-message";

const MODES: { value: Mode; label: string; hint: string; Icon: FC<{ className?: string }> }[] = [
  { value: "independent", label: "Chat", hint: "Each model answers on its own", Icon: MessagesSquareIcon },
  { value: "brainstorm", label: "Brainstorm", hint: "Two rounds, building on each other", Icon: LightbulbIcon },
  { value: "debate", label: "Debate", hint: "Opening, rebuttal, closing; one for, one against", Icon: GavelIcon },
  { value: "council", label: "Council", hint: "Both answer, review each other anonymously, chair synthesises", Icon: UsersIcon },
  {
    value: "research",
    label: "Research",
    hint: "Deep research with a cited report. You approve a brief first; a run takes 10–25 minutes and a lot of quota",
    Icon: BookOpenIcon,
  },
];

/** What "leading" means in each paired mode. */
const LEAD_ROLE: Record<Exclude<Mode, "independent">, string> = {
  brainstorm: "Opens",
  debate: "Argues for",
  council: "Chair",
  research: "Leads",
};

const same = (a: Speaker[], b: Speaker[]) => a.length === b.length && a.every((x) => b.includes(x));

type Option = { label: string; active: boolean; dots: Speaker[]; onSelect: () => void };

const Segmented: FC<{ ariaLabel: string; prefix?: string; options: Option[] }> = ({ ariaLabel, prefix, options }) => (
  <div role="radiogroup" aria-label={ariaLabel} className="bg-muted/60 flex items-center gap-0.5 rounded-full p-0.5 text-xs">
    {prefix && <span className="text-muted-foreground ps-2 pe-1">{prefix}</span>}
    {options.map((opt) => (
      <button
        key={opt.label}
        type="button"
        role="radio"
        aria-checked={opt.active}
        onClick={opt.onSelect}
        className={cn(
          "flex h-6 items-center gap-1.5 rounded-full px-2.5 font-medium transition-colors",
          opt.active ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
        )}
      >
        {opt.dots.map((t) => (
          <ModelDot key={t} author={t} className="size-1.5" />
        ))}
        {opt.label}
      </button>
    ))}
  </div>
);

const ModePicker: FC = () => {
  const mode = useCouncil((s) => s.mode);
  const setMode = useCouncil((s) => s.setMode);
  const current = MODES.find((m) => m.value === mode) ?? MODES[0];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={`Mode: ${current.label}`}
          className="text-muted-foreground hover:text-foreground hover:bg-muted/60 flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium"
        >
          <current.Icon className="size-3.5" />
          {current.label}
          <ChevronDownIcon className="size-3" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" className="w-72">
        <DropdownMenuRadioGroup value={mode} onValueChange={(v) => setMode(v as Mode)}>
          {MODES.map((m) => (
            <DropdownMenuRadioItem key={m.value} value={m.value} className="items-start py-2">
              <m.Icon className="mt-0.5 size-4" />
              <div className="flex flex-col">
                <span className="font-medium">{m.label}</span>
                <span className="text-muted-foreground text-xs">{m.hint}</span>
              </div>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

const WebToggle: FC = () => {
  const research = useCouncil((s) => s.mode === "research");
  const chosen = useCouncil((s) => s.web);
  const setWeb = useCouncil((s) => s.setWeb);
  const web = research || chosen;
  return (
    <TooltipIconButton
      tooltip={
        research
          ? "Research always uses the web"
          : web
            ? "Web search on: models may search and read pages"
            : "Web search off: models answer from what they know"
      }
      side="top"
      aria-pressed={web}
      disabled={research}
      onClick={() => setWeb(!web)}
      className={cn("size-7 rounded-full", web ? "text-foreground bg-muted/80" : "text-muted-foreground")}
    >
      <GlobeIcon className={cn(!web && "opacity-50")} />
    </TooltipIconButton>
  );
};

/**
 * Composer controls: the mode, plus who answers (Chat) or who leads (the paired modes).
 * A leading @gpt / @claude / @both in the message overrides the selection once.
 */
export const TargetPicker: FC = () => {
  const mode = useCouncil((s) => s.mode);
  const targets = useCouncil((s) => s.targets);
  const lead = useCouncil((s) => s.lead);
  const setTargets = useCouncil((s) => s.setTargets);
  const setLead = useCouncil((s) => s.setLead);

  const picker =
    mode === "independent" ? (
      <Segmented
        ariaLabel="Who should answer"
        options={[
          { label: "Both", dots: ["claude", "gpt"], targets: ["claude", "gpt"] as Speaker[] },
          { label: "Claude", dots: ["claude"], targets: ["claude"] as Speaker[] },
          { label: "GPT", dots: ["gpt"], targets: ["gpt"] as Speaker[] },
        ].map((o) => ({ ...o, dots: o.dots as Speaker[], active: same(o.targets, targets), onSelect: () => setTargets(o.targets) }))}
      />
    ) : (
      <Segmented
        ariaLabel={LEAD_ROLE[mode]}
        prefix={LEAD_ROLE[mode]}
        options={(["claude", "gpt"] as Speaker[]).map((s) => ({
          label: s === "claude" ? "Claude" : "GPT",
          dots: [s],
          active: lead === s,
          onSelect: () => setLead(s),
        }))}
      />
    );

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <WebToggle />
      <ModePicker />
      {picker}
    </div>
  );
};
