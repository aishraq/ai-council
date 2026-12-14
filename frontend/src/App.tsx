import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { FolderChip, FolderPage } from "@/components/council/folder-page";
import { ModelDot, ModelMessage } from "@/components/council/model-message";
import { Sidebar } from "@/components/council/sidebar";
import { TargetPicker } from "@/components/council/target-picker";
import { ThemeToggle } from "@/components/council/theme-toggle";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useCouncil } from "@/lib/council-store";
import { CouncilRuntimeProvider } from "@/lib/runtime";
import { cn } from "@/lib/utils";
import { useAuiEvent } from "@assistant-ui/react";
import { ChevronRightIcon, Loader2Icon, MessageSquarePlusIcon, PanelLeftIcon, XIcon } from "lucide-react";
import { HealthButton, HealthPanel, UpdateNotice } from "@/components/council/health-panel";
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
    <div className="mt-3">
      <FolderChip />
    </div>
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

/** Start a fresh chat that carries over a summary of this one. */
const ContinueButton: FC = () => {
  const currentId = useCouncil((s) => (s.openFolderId ? null : s.currentId));
  const running = useCouncil((s) => (s.currentId ? s.runningTurnByConversation[s.currentId] !== undefined : false));
  const continuing = useCouncil((s) => s.continuingId !== null);
  const continueConversation = useCouncil((s) => s.continueConversation);
  if (!currentId) return null;
  return (
    <TooltipIconButton
      tooltip={continuing ? "Summarising this chat…" : "Continue in a new chat, carrying over a summary"}
      disabled={running || continuing}
      onClick={() => void continueConversation(currentId)}
    >
      {continuing ? <Loader2Icon className="animate-spin" /> : <MessageSquarePlusIcon />}
    </TooltipIconButton>
  );
};

const Header: FC<{ onToggleSidebar: () => void }> = ({ onToggleSidebar }) => {
  const openFolderId = useCouncil((s) => s.openFolderId);
  const title = useCouncil((s) => s.conversations.find((c) => c.id === s.currentId)?.title ?? "New chat");
  // The folder of the open chat, or of the new chat about to be created.
  const folder = useCouncil((s) => {
    const fid = s.currentId ? s.conversations.find((c) => c.id === s.currentId)?.folder_id : s.newChatFolderId;
    return s.folders.find((f) => f.id === fid);
  });
  const openFolder = useCouncil((s) => s.openFolder);
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 px-3">
      <TooltipIconButton tooltip="Toggle sidebar" onClick={onToggleSidebar}>
        <PanelLeftIcon />
      </TooltipIconButton>
      <div className="flex min-w-0 flex-1 items-center gap-1 text-sm font-medium">
        {openFolderId ? (
          <span className="text-muted-foreground">Folder</span>
        ) : (
          <>
            {folder && (
              <>
                <button
                  type="button"
                  onClick={() => openFolder(folder.id)}
                  className="text-muted-foreground hover:text-foreground max-w-[40%] shrink-0 truncate"
                >
                  {folder.name}
                </button>
                <ChevronRightIcon className="text-muted-foreground size-3.5 shrink-0" />
              </>
            )}
            <span className="truncate">{title}</span>
          </>
        )}
      </div>
      <ContinueButton />
      <HealthButton />
      <ThemeToggle />
    </header>
  );
};

const MainArea: FC = () => {
  const openFolderId = useCouncil((s) => s.openFolderId);
  return (
    <div className="min-h-0 flex-1">
      {openFolderId ? <FolderPage folderId={openFolderId} /> : <Thread components={threadComponents} />}
    </div>
  );
};

const WIDE_QUERY = "(min-width: 768px)";

/** True while the window is wide enough for the sidebar to sit beside the chat rather than over it. */
function useIsWide(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE_QUERY).matches);
  useEffect(() => {
    const media = window.matchMedia(WIDE_QUERY);
    const onChange = () => setWide(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return wide;
}

export default function App() {
  const wide = useIsWide();
  const [sidebarOpen, setSidebarOpen] = useState(wide);

  // Crossing the breakpoint resets the sidebar: open beside the chat when wide, tucked away when narrow.
  useEffect(() => setSidebarOpen(wide), [wide]);

  // On a narrow window the sidebar covers the chat, so close it once something is picked.
  const currentId = useCouncil((s) => s.currentId);
  const openFolderId = useCouncil((s) => s.openFolderId);
  const newChatFolderId = useCouncil((s) => s.newChatFolderId);
  useEffect(() => {
    if (!window.matchMedia(WIDE_QUERY).matches) setSidebarOpen(false);
  }, [currentId, openFolderId, newChatFolderId]);

  return (
    <TooltipProvider>
      <CouncilRuntimeProvider>
        <AttachmentErrorListener />
        <HealthPanel />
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
              <Sidebar />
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
            <MainArea />
          </main>
        </div>
      </CouncilRuntimeProvider>
    </TooltipProvider>
  );
}
