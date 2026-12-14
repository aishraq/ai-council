import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { ThreadList } from "@/components/assistant-ui/elements/thread-list.aui";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { ModelDot, ModelMessage } from "@/components/council/model-message";
import { TargetPicker } from "@/components/council/target-picker";
import { ThemeToggle } from "@/components/council/theme-toggle";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useCouncil } from "@/lib/council-store";
import { CouncilRuntimeProvider } from "@/lib/runtime";
import { cn } from "@/lib/utils";
import { useAuiEvent } from "@assistant-ui/react";
import { PanelLeftIcon, XIcon } from "lucide-react";
import { api, type Health } from "@/lib/api";
import { useEffect, useState, type FC } from "react";

const Welcome: FC = () => (
  <div className="mx-auto flex w-full flex-col items-center px-4 pb-6 text-center">
    <div className="mb-3 flex items-center gap-1.5">
      <ModelDot author="claude" className="size-2.5" />
      <ModelDot author="gpt" className="size-2.5" />
    </div>
    <h1 className="text-2xl font-semibold tracking-tight">What are we thinking about?</h1>
    <p className="text-muted-foreground mt-2 max-w-md text-sm">
      Claude and GPT share this conversation and can see each other's replies. Choose a mode and who answers below,
      or start a message with @claude or @gpt.
    </p>
  </div>
);

const threadComponents = {
  AssistantMessage: ModelMessage,
  ComposerExtra: TargetPicker,
  Welcome,
};

/** assistant-ui drops files outside the accepted types before our adapter sees them; say so. */
const AttachmentErrorListener: FC = () => {
  const setError = useCouncil((s) => s.setError);
  useAuiEvent("composer.attachmentAddError", (event) => {
    if (event.reason === "not-accepted") {
      setError("That file type isn't supported yet. Use text, code, CSV, JSON, Markdown, PDF or an image.");
    }
  });
  return null;
};

const ErrorBanner: FC = () => {
  const error = useCouncil((s) => s.error);
  const clear = useCouncil((s) => s.clearError);
  if (!error) return null;
  return (
    <div className="border-destructive/40 bg-destructive/10 text-destructive mx-auto mt-2 flex w-full max-w-2xl items-center gap-2 rounded-md border px-3 py-2 text-sm dark:text-red-200">
      <span className="min-w-0 flex-1 break-words">{error}</span>
      <TooltipIconButton tooltip="Dismiss" onClick={clear}>
        <XIcon />
      </TooltipIconButton>
    </div>
  );
};

/** A gentle notice when a CLI changed since the last passing `./council check`. */
const UpdateNotice: FC = () => {
  const [health, setHealth] = useState<Health | null>(null);
  const [dismissed, setDismissed] = useState(false);
  useEffect(() => {
    api.health().then(setHealth, () => {});
  }, []);
  const changed = health?.versions.changed ?? [];
  if (dismissed || changed.length === 0) return null;
  const { installed, checked } = health!.versions;
  const describe = (cli: "claude" | "codex") => {
    const name = cli === "claude" ? "Claude Code" : "Codex";
    return checked[cli] ? `${name} (${checked[cli]} → ${installed[cli]})` : `${name} (${installed[cli]})`;
  };
  const neverChecked = !health!.versions.checked.checked_at;
  return (
    <div className="border-border bg-muted/50 text-muted-foreground mx-auto mt-2 flex w-full max-w-2xl items-center gap-2 rounded-md border px-3 py-2 text-sm">
      <span className="min-w-0 flex-1">
        {neverChecked
          ? "The CLIs haven't been health-checked yet. "
          : `${changed.map(describe).join(" and ")} changed since the last health check. `}
        Run <code className="text-foreground">./council check</code> in the terminal to confirm everything still works.
      </span>
      <TooltipIconButton tooltip="Dismiss" onClick={() => setDismissed(true)}>
        <XIcon />
      </TooltipIconButton>
    </div>
  );
};

const Header: FC<{ onToggleSidebar: () => void }> = ({ onToggleSidebar }) => {
  const title = useCouncil((s) => s.conversations.find((c) => c.id === s.currentId)?.title ?? "New chat");
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 px-3">
      <TooltipIconButton tooltip="Toggle sidebar" onClick={onToggleSidebar}>
        <PanelLeftIcon />
      </TooltipIconButton>
      <div className="min-w-0 flex-1 truncate text-sm font-medium">{title}</div>
      <ThemeToggle />
    </header>
  );
};

export default function App() {
  const [sidebarOpen, setSidebarOpen] = useState(() => window.matchMedia("(min-width: 768px)").matches);

  return (
    <TooltipProvider>
      <CouncilRuntimeProvider>
        <AttachmentErrorListener />
        <div className="bg-background text-foreground flex h-full overflow-hidden">
          {/* Sidebar: inline on wide screens, an overlay on narrow ones */}
          <aside
            className={cn(
              "bg-muted/40 border-border flex w-64 shrink-0 flex-col border-r transition-[margin] duration-200",
              "max-md:bg-background max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-40 max-md:shadow-xl",
              !sidebarOpen && "-ml-64",
            )}
          >
            <div className="flex h-12 items-center gap-2 px-4 text-sm font-semibold">
              <ModelDot author="claude" />
              <ModelDot author="gpt" className="-ml-1" />
              AI Council
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
              <ThreadList />
            </div>
          </aside>
          {sidebarOpen && (
            <div
              className="fixed inset-0 z-30 bg-black/30 md:hidden"
              onClick={() => setSidebarOpen(false)}
              aria-hidden
            />
          )}

          <main className="flex min-w-0 flex-1 flex-col">
            <Header onToggleSidebar={() => setSidebarOpen((o) => !o)} />
            <ErrorBanner />
            <UpdateNotice />
            <div className="min-h-0 flex-1">
              <Thread components={threadComponents} />
            </div>
          </main>
        </div>
      </CouncilRuntimeProvider>
    </TooltipProvider>
  );
}
