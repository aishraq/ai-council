import { MarkdownText } from "@/components/assistant-ui/elements/markdown-text";
import { SyntaxHighlighter } from "@/components/assistant-ui/elements/shiki-highlighter.aui";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { Button } from "@/components/ui/button";
import type { Author, MessageStatus, WebActivity } from "@/lib/api";
import { useCouncil } from "@/lib/council-store";
import { cn } from "@/lib/utils";
import { ActionBarPrimitive, AuiIf, MessagePrimitive, useAuiState } from "@assistant-ui/react";
import {
  BookOpenIcon,
  CheckIcon,
  ChevronRightIcon,
  CopyIcon,
  GlobeIcon,
  RefreshCwIcon,
  SearchIcon,
  SquareIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { useEffect, useState, type FC } from "react";

type Custom = {
  author?: Author;
  model?: string | null;
  label?: string | null;
  status?: MessageStatus;
  error?: string | null;
  durationMs?: number | null;
  intermediate?: boolean;
  turnId?: string;
  activity?: WebActivity[];
  turnMode?: string;
  turnStatus?: string;
};

export const BRIEF_LABEL = "Research brief";

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** "6 searches · 4 pages", for a collapsed working step. */
function countsOf(activity: WebActivity[]): string | null {
  const searches = activity.filter((a) => a.kind === "search").length;
  const pages = activity.length - searches;
  const parts = [
    searches && `${searches} ${searches === 1 ? "search" : "searches"}`,
    pages && `${pages} ${pages === 1 ? "page" : "pages"}`,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}

const describe = (a: WebActivity) => (a.kind === "search" ? `Searching “${a.detail}”` : `Reading ${hostOf(a.detail)}`);

/** Web steps: the latest one live while generating, then a collapsible summary with links. */
const WebActivityView: FC<{ activity: WebActivity[]; live: boolean }> = ({ activity, live }) => {
  const [open, setOpen] = useState(false);
  if (!activity.length) return null;
  if (live) {
    return (
      <div className="text-muted-foreground flex items-center gap-2 px-2 py-1 text-sm" role="status">
        <GlobeIcon className="size-3.5 shrink-0" />
        <span className="shimmer truncate">{describe(activity[activity.length - 1])}…</span>
      </div>
    );
  }
  const searches = activity.filter((a) => a.kind === "search").length;
  const pages = activity.length - searches;
  const summary = [
    searches && `Searched ${searches} ${searches === 1 ? "query" : "queries"}`,
    pages && `read ${pages} ${pages === 1 ? "page" : "pages"}`,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="px-2 pb-1 text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="text-muted-foreground hover:text-foreground flex items-center gap-1.5"
      >
        <GlobeIcon className="size-3.5" />
        {summary.charAt(0).toUpperCase() + summary.slice(1)}
        <ChevronRightIcon className={cn("size-3 transition-transform", open && "rotate-90")} />
      </button>
      {open && (
        <ul className="text-muted-foreground mt-1.5 flex flex-col gap-1 ps-5">
          {activity.map((a, i) => (
            <li key={i} className="flex min-w-0 items-center gap-1.5">
              {a.kind === "search" ? (
                <>
                  <SearchIcon className="size-3 shrink-0" />
                  <span className="truncate">{a.detail}</span>
                </>
              ) : (
                <>
                  <GlobeIcon className="size-3 shrink-0" />
                  <a href={a.detail} target="_blank" rel="noopener noreferrer" className="truncate underline-offset-2 hover:underline">
                    {a.detail}
                  </a>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

export const MODEL_NAMES: Record<Author, string> = { user: "You", claude: "Claude", gpt: "GPT" };
export const SUMMARY_LABEL = "Summary of earlier chat";

/** On a carried-over summary: a link back to the chat it summarises. */
const OriginalChatLink: FC = () => {
  const original = useCouncil((s) => {
    const from = s.conversations.find((c) => c.id === s.currentId)?.continued_from;
    return from ? s.conversations.find((c) => c.id === from) : undefined;
  });
  const openConversation = useCouncil((s) => s.openConversation);
  if (!original) return null;
  return (
    <button
      type="button"
      onClick={() => void openConversation(original.id)}
      className="text-muted-foreground hover:text-foreground ms-1 truncate text-xs underline-offset-2 hover:underline"
    >
      Open the original chat
    </button>
  );
};

const markdownComponents = { SyntaxHighlighter };

const CodeAwareMarkdown: FC = () => <MarkdownText components={markdownComponents} />;

export const ModelDot: FC<{ author: Author; className?: string }> = ({ author, className }) => (
  <span
    aria-hidden
    className={cn(
      "inline-block size-2 shrink-0 rounded-full",
      author === "claude" ? "bg-claude" : author === "gpt" ? "bg-gpt" : "bg-muted-foreground",
      className,
    )}
  />
);

function formatDuration(ms: number | null | undefined): string | null {
  if (!ms) return null;
  return ms < 10_000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms / 1000)}s`;
}

const MessageHeader: FC<{ custom: Custom; collapsed?: boolean; onToggle?: () => void }> = ({
  custom,
  collapsed,
  onToggle,
}) => {
  const author = custom.author ?? "claude";
  const duration = custom.status === "complete" ? formatDuration(custom.durationMs) : null;
  const content = (
    <>
      {onToggle && (
        <ChevronRightIcon
          className={cn("text-muted-foreground size-3.5 transition-transform", !collapsed && "rotate-90")}
        />
      )}
      <ModelDot author={author} />
      <span className="text-foreground font-medium">{MODEL_NAMES[author]}</span>
      {custom.label && <span className="text-muted-foreground">· {custom.label}</span>}
      {(custom.model || duration) && (
        <span className="text-muted-foreground/70 text-xs">{[custom.model, duration].filter(Boolean).join(" · ")}</span>
      )}
      {collapsed && countsOf(custom.activity ?? []) && (
        <span className="text-muted-foreground/70 text-xs">{countsOf(custom.activity ?? [])}</span>
      )}
      {collapsed && custom.status === "streaming" && (
        <span className="text-muted-foreground shimmer text-xs">
          {(custom.activity ?? []).length ? "researching…" : "writing…"}
        </span>
      )}
    </>
  );
  if (!onToggle) return <div className="mb-1 flex items-center gap-2 px-2 text-sm">{content}</div>;
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={!collapsed}
      className="hover:bg-muted/60 mb-1 flex items-center gap-2 rounded-md px-2 py-0.5 text-sm"
    >
      {content}
    </button>
  );
};

const Thinking: FC<{ author: Author }> = ({ author }) => (
  <div className="text-muted-foreground flex items-center gap-2 px-2 py-1 text-sm" role="status">
    <span className="shimmer">{MODEL_NAMES[author]} is thinking…</span>
  </div>
);

/** Regenerate: one reply in independent mode, otherwise the whole turn. Only on the latest turn. */
const RegenerateButton: FC<{ custom: Custom; messageId: string }> = ({ custom, messageId }) => {
  const isLatestTurn = useCouncil((s) => {
    const list = s.currentId ? s.messagesById[s.currentId] : undefined;
    return list !== undefined && list.at(-1)?.turn_id === custom.turnId;
  });
  const regenerateMessage = useCouncil((s) => s.regenerateMessage);
  const regenerateTurn = useCouncil((s) => s.regenerateTurn);
  // Rerunning research is expensive, so it takes a second click within a few seconds.
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 5000);
    return () => clearTimeout(t);
  }, [armed]);
  if (!isLatestTurn || custom.label === SUMMARY_LABEL) return null;

  // Independent replies carry no step label; every other mode labels its steps.
  const single = !custom.label;
  const research = custom.turnMode === "research";
  if (research && armed) {
    return (
      <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void regenerateTurn()}>
        <RefreshCwIcon className="size-3.5" /> Rerun the whole research? It takes 10–25 minutes
      </Button>
    );
  }
  return (
    <TooltipIconButton
      tooltip={research ? "Rerun the research" : single ? "Regenerate this reply" : "Regenerate this turn"}
      onClick={() => (research ? setArmed(true) : void (single ? regenerateMessage(messageId) : regenerateTurn()))}
    >
      <RefreshCwIcon />
    </TooltipIconButton>
  );
};

/** Under a research brief: start the run, or discard the brief. Replying in Research mode revises it instead. */
const BriefActions: FC<{ custom: Custom; messageId: string }> = ({ custom, messageId }) => {
  const waiting = useCouncil((s) => {
    const cid = s.currentId;
    const list = cid ? s.messagesById[cid] : undefined;
    return (
      cid !== null &&
      list?.at(-1)?.turn_id === custom.turnId &&
      s.runningTurnByConversation[cid] === undefined &&
      s.sendingTo !== cid
    );
  });
  const startResearch = useCouncil((s) => s.startResearch);
  const discardBrief = useCouncil((s) => s.discardBrief);
  if (custom.status !== "complete") return null;
  if (custom.turnStatus === "discarded") {
    return <div className="text-muted-foreground px-2 pt-1 text-xs">Discarded. Ask a new question to start again.</div>;
  }
  if (!waiting) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 px-2 pt-2">
      <Button size="sm" onClick={() => void startResearch(messageId)}>
        <BookOpenIcon className="size-4" /> Start research
      </Button>
      <Button size="sm" variant="ghost" onClick={() => void discardBrief()}>
        Discard
      </Button>
      <span className="text-muted-foreground text-xs">
        Or reply in Research mode to change the scope. A run takes 10 to 25 minutes.
      </span>
    </div>
  );
};

export const ModelMessage: FC = () => {
  const custom = useAuiState((s) => s.message.metadata.custom) as Custom;
  const messageId = useAuiState((s) => s.message.id);
  const isEmpty = useAuiState((s) => s.message.content.every((p) => p.type !== "text" || p.text.length === 0));
  const [collapsed, setCollapsed] = useState(true);
  const author = custom.author ?? "claude";
  const status = custom.status ?? "complete";
  const isBrief = custom.label === BRIEF_LABEL;
  // A brief is a hidden working message, but it's shown open: the user needs to read it before starting.
  const collapsible = custom.intermediate === true && !isBrief;
  const hidden = collapsible && collapsed;

  return (
    <MessagePrimitive.Root
      data-slot="aui_assistant-message-root"
      data-role="assistant"
      data-author={author}
      className={cn(
        "fade-in slide-in-from-bottom-1 animate-in relative duration-150 motion-reduce:animate-none",
        collapsible && "-my-3 opacity-90",
      )}
    >
      <div className={cn("border-l-2 pl-2", author === "claude" ? "border-claude/50" : "border-gpt/50")}>
        <MessageHeader
          custom={custom}
          collapsed={hidden}
          onToggle={collapsible ? () => setCollapsed((c) => !c) : undefined}
        />

        {!hidden && (
          <WebActivityView activity={custom.activity ?? []} live={status === "streaming" && isEmpty} />
        )}

        {!hidden &&
          (status === "streaming" && isEmpty ? (
            (custom.activity ?? []).length === 0 && <Thinking author={author} />
          ) : (
            <div
              className={cn(
                "text-foreground px-2 leading-relaxed wrap-break-word",
                collapsible && "text-muted-foreground text-sm",
              )}
            >
              <MessagePrimitive.Parts components={{ Text: CodeAwareMarkdown }} />
            </div>
          ))}

        {status === "stopped" && (
          <div className="text-muted-foreground mt-1 flex items-center gap-1.5 px-2 text-xs">
            <SquareIcon className="size-3 fill-current" />
            {isEmpty ? "Stopped before replying" : "Stopped"}
          </div>
        )}

        {status === "error" && (
          <div className="border-destructive/40 bg-destructive/10 text-destructive mx-2 mt-2 flex items-start gap-2 rounded-md border p-3 text-sm dark:text-red-200">
            <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 flex-1 break-words">{custom.error ?? "Something went wrong"}</span>
          </div>
        )}

        {!hidden && (
          <div className="ms-1 flex min-h-8 items-center pt-1">
            <ActionBarPrimitive.Root hideWhenRunning autohide="never" className="text-muted-foreground flex gap-1">
              {!isEmpty && (
                <ActionBarPrimitive.Copy asChild>
                  <TooltipIconButton tooltip="Copy">
                    <AuiIf condition={(s) => s.message.isCopied}>
                      <CheckIcon />
                    </AuiIf>
                    <AuiIf condition={(s) => !s.message.isCopied}>
                      <CopyIcon />
                    </AuiIf>
                  </TooltipIconButton>
                </ActionBarPrimitive.Copy>
              )}
              <RegenerateButton custom={custom} messageId={messageId} />
            </ActionBarPrimitive.Root>
            {custom.label === SUMMARY_LABEL && <OriginalChatLink />}
          </div>
        )}

        {isBrief && <BriefActions custom={custom} messageId={messageId} />}
      </div>
    </MessagePrimitive.Root>
  );
};
