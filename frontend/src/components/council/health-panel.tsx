import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { api, readEvents, runHealthCheck, type CheckEvent, type Health, type ProbeResult } from "@/lib/api";
import { cn } from "@/lib/utils";
import { CheckIcon, CircleAlertIcon, Loader2Icon, StethoscopeIcon, XIcon } from "lucide-react";
import { useEffect, type FC } from "react";
import { create } from "zustand";

type Cli = "claude" | "codex";
const CLI_NAMES: Record<Cli, string> = { claude: "Claude Code", codex: "Codex" };

type Outcome = { ok: boolean; diagnostics: string | null; repairHint: string | null };

type HealthState = {
  open: boolean;
  health: Health | null;
  running: boolean;
  probes: ProbeResult[];
  outcome: Outcome | null;
  error: string | null;
  noticeDismissed: boolean;
  setOpen: (open: boolean) => void;
  dismissNotice: () => void;
  refresh: () => Promise<void>;
  run: () => Promise<void>;
};

/** Shared by the header button, the update notice and the panel itself. */
export const useHealth = create<HealthState>((set, get) => ({
  open: false,
  health: null,
  running: false,
  probes: [],
  outcome: null,
  error: null,
  noticeDismissed: false,
  setOpen: (open) => set({ open }),
  dismissNotice: () => set({ noticeDismissed: true }),
  refresh: async () => {
    try {
      set({ health: await api.health() });
    } catch {
      // the notice simply doesn't show if health can't be read
    }
  },
  run: async () => {
    if (get().running) return;
    set({ running: true, probes: [], outcome: null, error: null });
    try {
      const res = await runHealthCheck();
      await readEvents<CheckEvent>(res, (e) => {
        if (e.event === "probe") set((s) => ({ probes: [...s.probes, e.data] }));
        if (e.event === "done")
          set({ outcome: { ok: e.data.ok, diagnostics: e.data.diagnostics, repairHint: e.data.repair_hint } });
      });
    } catch (err) {
      set({ error: String(err).replace(/^Error: \d+: /, "") });
    } finally {
      set({ running: false });
      await get().refresh();
    }
  },
}));

const StatusIcon: FC<{ status: ProbeResult["status"] }> = ({ status }) =>
  status === "pass" ? (
    <CheckIcon className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
  ) : status === "warn" ? (
    <CircleAlertIcon className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400" />
  ) : (
    <XIcon className="text-destructive mt-0.5 size-4 shrink-0" />
  );

const CliSection: FC<{ cli: Cli }> = ({ cli }) => {
  const { health, probes, running } = useHealth();
  const mine = probes.filter((p) => p.cli === cli);
  const installed = health?.versions.installed[cli];
  const checked = health?.versions.checked[cli];
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-medium">{CLI_NAMES[cli]}</h3>
        <span className="text-muted-foreground truncate text-xs">
          {installed ?? "not found"}
          {checked && checked !== installed && ` · last passed: ${checked}`}
        </span>
      </div>
      {mine.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {mine.map((p) => (
            <li key={p.name} className="flex items-start gap-2 text-sm">
              <StatusIcon status={p.status} />
              <div className="min-w-0 flex-1">
                <span className="font-medium">{p.name}</span>
                <span className="text-muted-foreground"> · {p.detail}</span>
                {p.seconds > 0 && <span className="text-muted-foreground/70 text-xs"> ({p.seconds}s)</span>}
                {p.status === "fail" && p.error && (
                  <div className="text-destructive mt-0.5 text-xs break-words">{p.error}</div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {running && (
        <div className="text-muted-foreground flex items-center gap-2 text-sm">
          <Loader2Icon className="size-3.5 animate-spin" />
          <span className="shimmer">Testing…</span>
        </div>
      )}
    </section>
  );
};

export const HealthPanel: FC = () => {
  const { open, setOpen, running, outcome, error, health, run, refresh } = useHealth();

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const checkedAt = health?.versions.checked.checked_at;
  const failed = useHealth((s) => s.probes.filter((p) => p.status === "fail").length);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Health check</DialogTitle>
          <DialogDescription>
            Confirms the app still works with the installed Claude Code and Codex. It sends about nine short test
            messages through each part of the app (replies, subscription login, the tool lockdown, web search and
            images), using your subscriptions. It takes about a minute.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-5 py-1">
          <CliSection cli="claude" />
          <CliSection cli="codex" />
        </div>

        {error && <p className="text-destructive text-sm">{error}</p>}

        {outcome &&
          (outcome.ok ? (
            <p className="rounded-md bg-emerald-500/10 px-3 py-2 text-sm text-emerald-800 dark:text-emerald-200">
              All checks passed. The versions are recorded, so the update notice is cleared.
            </p>
          ) : (
            <div className="border-destructive/40 bg-destructive/10 rounded-md border px-3 py-2 text-sm">
              <p className="text-destructive font-medium">
                {failed} check{failed === 1 ? "" : "s"} failed.
              </p>
              <p className="text-muted-foreground mt-1">
                The raw output of each failing call is saved in <code className="text-foreground">{outcome.diagnostics}</code>.{" "}
                {outcome.repairHint}
              </p>
            </div>
          ))}

        <div className="flex items-center justify-between gap-3 pt-1">
          <span className="text-muted-foreground text-xs">
            {checkedAt ? `Last passed ${new Date(checkedAt).toLocaleString()}` : "Never run"}
          </span>
          <Button onClick={() => void run()} disabled={running}>
            {running ? (
              <>
                <Loader2Icon className="size-4 animate-spin" /> Running…
              </>
            ) : outcome ? (
              "Run again"
            ) : (
              "Run check"
            )}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export const HealthButton: FC = () => {
  const setOpen = useHealth((s) => s.setOpen);
  const needsCheck = useHealth((s) => (s.health?.versions.changed.length ?? 0) > 0);
  return (
    <TooltipIconButton tooltip="Health check" onClick={() => setOpen(true)} className="relative">
      <StethoscopeIcon />
      {needsCheck && <span className={cn("absolute top-1 right-1 size-1.5 rounded-full bg-amber-500")} />}
    </TooltipIconButton>
  );
};

/** A gentle notice when a CLI changed since the last passing check. */
export const UpdateNotice: FC = () => {
  const { health, noticeDismissed, dismissNotice, setOpen } = useHealth();
  const changed = health?.versions.changed ?? [];
  if (noticeDismissed || changed.length === 0 || !health) return null;
  const { installed, checked } = health.versions;
  const describe = (cli: Cli) =>
    checked[cli] ? `${CLI_NAMES[cli]} (${checked[cli]} → ${installed[cli]})` : `${CLI_NAMES[cli]} (${installed[cli]})`;
  return (
    <div className="border-border bg-muted/50 text-muted-foreground mx-auto mt-2 flex w-full max-w-2xl items-center gap-2 rounded-md border px-3 py-2 text-sm">
      <span className="min-w-0 flex-1">
        {checked.checked_at
          ? `${changed.map(describe).join(" and ")} changed since the last health check.`
          : "The CLIs haven't been health-checked yet."}
      </span>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        Run check
      </Button>
      <TooltipIconButton tooltip="Dismiss" onClick={dismissNotice}>
        <XIcon />
      </TooltipIconButton>
    </div>
  );
};
