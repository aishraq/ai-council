import { MarkdownText } from "@/components/assistant-ui/elements/markdown-text";
import { SyntaxHighlighter } from "@/components/assistant-ui/elements/shiki-highlighter.aui";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import type { Author, MessageStatus } from "@/lib/api";
import { cn } from "@/lib/utils";
import { ActionBarPrimitive, AuiIf, MessagePrimitive, useAuiState } from "@assistant-ui/react";
import { CheckIcon, CopyIcon, SquareIcon, TriangleAlertIcon } from "lucide-react";
import type { FC } from "react";

type Custom = {
  author?: Author;
  model?: string | null;
  label?: string | null;
  status?: MessageStatus;
  error?: string | null;
  durationMs?: number | null;
};

export const MODEL_NAMES: Record<Author, string> = { user: "You", claude: "Claude", gpt: "GPT" };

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

const MessageHeader: FC<{ custom: Custom }> = ({ custom }) => {
  const author = custom.author ?? "claude";
  const duration = custom.status === "complete" ? formatDuration(custom.durationMs) : null;
  return (
    <div className="mb-1 flex items-center gap-2 px-2 text-sm">
      <ModelDot author={author} />
      <span className="text-foreground font-medium">{MODEL_NAMES[author]}</span>
      {custom.label && <span className="text-muted-foreground">· {custom.label}</span>}
      {(custom.model || duration) && (
        <span className="text-muted-foreground/70 text-xs">
          {[custom.model, duration].filter(Boolean).join(" · ")}
        </span>
      )}
    </div>
  );
};

const Thinking: FC<{ author: Author }> = ({ author }) => (
  <div className="text-muted-foreground flex items-center gap-2 px-2 py-1 text-sm" role="status">
    <span className="shimmer">{MODEL_NAMES[author]} is thinking…</span>
  </div>
);

export const ModelMessage: FC = () => {
  const custom = useAuiState((s) => s.message.metadata.custom) as Custom;
  const isEmpty = useAuiState((s) =>
    s.message.content.every((p) => p.type !== "text" || p.text.length === 0),
  );
  const author = custom.author ?? "claude";
  const status = custom.status ?? "complete";

  return (
    <MessagePrimitive.Root
      data-slot="aui_assistant-message-root"
      data-role="assistant"
      data-author={author}
      className="fade-in slide-in-from-bottom-1 animate-in relative duration-150 motion-reduce:animate-none"
    >
      <div
        className={cn(
          "border-l-2 pl-2",
          author === "claude" ? "border-claude/50" : "border-gpt/50",
        )}
      >
        <MessageHeader custom={custom} />

        {status === "streaming" && isEmpty ? (
          <Thinking author={author} />
        ) : (
          <div className="text-foreground px-2 leading-relaxed wrap-break-word">
            <MessagePrimitive.Parts components={{ Text: CodeAwareMarkdown }} />
          </div>
        )}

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

        <div className="ms-1 flex min-h-8 items-center pt-1">
          {!isEmpty && (
          <ActionBarPrimitive.Root
            hideWhenRunning
            autohide="never"
            className="text-muted-foreground flex gap-1"
          >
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
          </ActionBarPrimitive.Root>
          )}
        </div>
      </div>
    </MessagePrimitive.Root>
  );
};
