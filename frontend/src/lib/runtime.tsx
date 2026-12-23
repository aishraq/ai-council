import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type AppendMessage,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import { useEffect, useMemo, type ReactNode } from "react";
import type { Message } from "./api";
import { councilAttachmentAdapter, toUiAttachment } from "./attachments";
import { useCouncil } from "./council-store";

const NEW_THREAD_ID = "__new__";
const EMPTY: Message[] = [];

function toStatus(m: Message): ThreadMessageLike["status"] {
  switch (m.status) {
    case "streaming":
      return { type: "running" };
    case "complete":
      return { type: "complete", reason: "stop" };
    case "stopped":
      return { type: "incomplete", reason: "cancelled" };
    case "error":
      return { type: "incomplete", reason: "error", error: m.error ?? "Unknown error" };
  }
}

function convertMessage(m: Message): ThreadMessageLike {
  const custom = {
    author: m.author,
    model: m.model,
    label: m.label,
    status: m.status,
    error: m.error,
    durationMs: m.duration_ms,
    intermediate: m.intermediate,
    turnId: m.turn_id,
    activity: m.activity ?? [],
    turnMode: m.turn_mode,
    turnStatus: m.turn_status,
  };
  return {
    id: m.id,
    role: m.role,
    content: [{ type: "text", text: m.content }],
    createdAt: new Date(m.created_at),
    ...(m.role === "assistant" ? { status: toStatus(m) } : {}),
    ...(m.role === "user" && m.attachments?.length ? { attachments: m.attachments.map(toUiAttachment) } : {}),
    metadata: { custom },
  };
}

function textOf(message: AppendMessage): string {
  return message.content
    .map((part) => (part.type === "text" ? part.text : ""))
    .join("\n")
    .trim();
}

export function CouncilRuntimeProvider({ children }: { children: ReactNode }) {
  const currentId = useCouncil((s) => s.currentId);
  const messages = useCouncil((s) => (s.currentId ? (s.messagesById[s.currentId] ?? EMPTY) : EMPTY));
  const conversations = useCouncil((s) => s.conversations);
  const conversationsLoaded = useCouncil((s) => s.conversationsLoaded);
  const isLoading = useCouncil((s) => s.loadingId !== null && s.loadingId === s.currentId);
  const isRunning = useCouncil(
    (s) =>
      (s.currentId !== null && s.runningTurnByConversation[s.currentId] !== undefined) ||
      (s.sendingTo !== null && s.sendingTo === (s.currentId ?? "new")),
  );

  const { send, stop, newChat, openConversation, renameConversation, deleteConversation, refreshConversations } =
    useCouncil.getState();

  useEffect(() => {
    void refreshConversations();
  }, [refreshConversations]);

  const threads = useMemo(
    () => conversations.map((c) => ({ status: "regular" as const, id: c.id, title: c.title })),
    [conversations],
  );

  const runtime = useExternalStoreRuntime<Message>({
    messages,
    isRunning,
    isLoading,
    convertMessage,
    onNew: async (message) => {
      const text = textOf(message);
      const attachmentIds = (message.attachments ?? []).map((a) => a.id);
      if (text || attachmentIds.length) await send(text, attachmentIds);
    },
    onCancel: stop,
    adapters: {
      attachments: councilAttachmentAdapter,
      threadList: {
        threadId: currentId ?? NEW_THREAD_ID,
        isLoading: !conversationsLoaded,
        threads,
        onSwitchToNewThread: newChat,
        onSwitchToThread: (id) => openConversation(id),
        onRename: (id, title) => renameConversation(id, title),
        onDelete: (id) => deleteConversation(id),
      },
    },
  });

  return <AssistantRuntimeProvider runtime={runtime}>{children}</AssistantRuntimeProvider>;
}
