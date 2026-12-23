export type Speaker = "claude" | "gpt";
export type Author = Speaker | "user";
export type MessageStatus = "streaming" | "complete" | "stopped" | "error";
export type Mode = "independent" | "brainstorm" | "debate" | "council" | "research";
export type WebActivity = { kind: "search" | "fetch"; detail: string };
export type Attachment = {
  id: string;
  name: string;
  mime: string;
  size: number;
  kind: "text" | "image";
  truncated: boolean;
};

export type Conversation = {
  id: string;
  title: string;
  folder_id: string | null;
  continued_from: string | null;
  created_at: string;
  updated_at: string;
};

export type Folder = {
  id: string;
  name: string;
  instructions: string;
  attachments: Attachment[];
  text_chars: number;
  max_text_chars?: number;
  created_at: string;
  updated_at: string;
};

export type Message = {
  id: string;
  conversation_id: string;
  turn_id: string;
  role: "user" | "assistant";
  author: Author;
  model: string | null;
  label: string | null;
  content: string;
  status: MessageStatus;
  error: string | null;
  duration_ms: number | null;
  intermediate: boolean;
  activity: WebActivity[];
  attachments: Attachment[];
  /** The mode and status of the message's turn; a research brief is waiting while its turn is "complete". */
  turn_mode?: string;
  turn_status?: string;
  created_at: string;
};

export type Health = {
  versions: {
    installed: { claude: string | null; codex: string | null };
    checked: { claude?: string; codex?: string; checked_at?: string };
    changed: ("claude" | "codex")[];
  };
};

export type ConversationDetail = Conversation & {
  messages: Message[];
  running_turn_id: string | null;
};

export type TurnEvent =
  | {
      event: "turn_started";
      data: {
        turn_id: string;
        conversation_id: string;
        mode: string;
        user_message: Message;
        messages: Message[];
      };
    }
  | { event: "message_started"; data: { message: Message } }
  | { event: "delta"; data: { message_id: string; text: string } }
  | { event: "activity"; data: { message_id: string; kind: WebActivity["kind"]; detail: string; reset: boolean } }
  | {
      event: "message_done";
      data: {
        message_id: string;
        status: MessageStatus;
        content: string;
        error: string | null;
        model: string | null;
        duration_ms: number;
      };
    }
  | { event: "turn_done"; data: { turn_id: string; status: string } };

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      // body was not JSON
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

const headers = { "content-type": "application/json" };

export const api = {
  health: () => fetch("/api/health").then(json<Health>),
  listConversations: () => fetch("/api/conversations").then(json<Conversation[]>),
  getConversation: (id: string) => fetch(`/api/conversations/${id}`).then(json<ConversationDetail>),
  createConversation: (folderId: string | null = null) =>
    fetch("/api/conversations", { method: "POST", headers, body: JSON.stringify({ folder_id: folderId }) }).then(
      json<Conversation>,
    ),
  continueConversation: (id: string) =>
    fetch(`/api/conversations/${id}/continue`, { method: "POST" }).then(json<Conversation>),
  moveConversation: (id: string, folderId: string | null) =>
    fetch(`/api/conversations/${id}`, { method: "PATCH", headers, body: JSON.stringify({ folder_id: folderId }) }).then(
      json<Conversation>,
    ),
  listFolders: () => fetch("/api/folders").then(json<Folder[]>),
  getFolder: (id: string) => fetch(`/api/folders/${id}`).then(json<Folder>),
  createFolder: (name: string) =>
    fetch("/api/folders", { method: "POST", headers, body: JSON.stringify({ name }) }).then(json<Folder>),
  updateFolder: (id: string, changes: { name?: string; instructions?: string }) =>
    fetch(`/api/folders/${id}`, { method: "PATCH", headers, body: JSON.stringify(changes) }).then(json<Folder>),
  deleteFolder: async (id: string) => {
    const res = await fetch(`/api/folders/${id}`, { method: "DELETE" });
    if (!res.ok && res.status !== 404) throw new Error(`${res.status}: ${res.statusText}`);
  },
  addFolderFile: (id: string, attachmentId: string) =>
    fetch(`/api/folders/${id}/files`, {
      method: "POST",
      headers,
      body: JSON.stringify({ attachment_id: attachmentId }),
    }).then(json<Folder>),
  removeFolderFile: (id: string, attachmentId: string) =>
    fetch(`/api/folders/${id}/files/${attachmentId}`, { method: "DELETE" }).then(json<Folder>),
  renameConversation: (id: string, title: string) =>
    fetch(`/api/conversations/${id}`, { method: "PATCH", headers, body: JSON.stringify({ title }) }).then(
      json<Conversation>,
    ),
  deleteConversation: async (id: string) => {
    const res = await fetch(`/api/conversations/${id}`, { method: "DELETE" });
    if (!res.ok && res.status !== 404) throw new Error(`${res.status}: ${res.statusText}`);
  },
  stopTurn: (turnId: string) =>
    fetch(`/api/turns/${turnId}/stop`, { method: "POST" }).then(json<{ stopped: boolean }>),

  startTurn: (
    conversationId: string,
    text: string,
    targets: Speaker[],
    mode: Mode,
    web: boolean,
    attachmentIds: string[],
  ) =>
    fetch(`/api/conversations/${conversationId}/turns`, {
      method: "POST",
      headers,
      body: JSON.stringify({ text, targets, mode, web, attachment_ids: attachmentIds }),
    }),
  uploadAttachment: (file: File) => {
    const body = new FormData();
    body.append("file", file);
    return fetch("/api/attachments", { method: "POST", body }).then(json<Attachment>);
  },
  startResearch: (conversationId: string, briefId: string) =>
    fetch(`/api/conversations/${conversationId}/research/start`, {
      method: "POST",
      headers,
      body: JSON.stringify({ brief_id: briefId }),
    }),
  discardBrief: async (conversationId: string) => {
    const res = await fetch(`/api/conversations/${conversationId}/research/discard`, { method: "POST" });
    if (!res.ok) await json(res);
  },
  regenerateTurn: (conversationId: string) =>
    fetch(`/api/conversations/${conversationId}/regenerate`, { method: "POST" }),
  regenerateMessage: (messageId: string) => fetch(`/api/messages/${messageId}/regenerate`, { method: "POST" }),
  turnEvents: (turnId: string) => fetch(`/api/turns/${turnId}/events`),
};

export type ProbeResult = {
  cli: "claude" | "codex";
  name: string;
  status: "pass" | "fail" | "warn";
  detail: string;
  seconds: number;
  error: string | null;
};

export type CheckEvent =
  | { event: "started"; data: { versions: { claude: string | null; codex: string | null } } }
  | { event: "probe"; data: ProbeResult }
  | { event: "done"; data: { ok: boolean; diagnostics: string | null; repair_hint: string | null } };

export const runHealthCheck = () => fetch("/api/check", { method: "POST" });

/** Read a Server-Sent Events response body and call onEvent for each event. */
export async function readTurnEvents(res: Response, onEvent: (e: TurnEvent) => void): Promise<void> {
  return readEvents<TurnEvent>(res, onEvent);
}

export async function readEvents<T extends { event: string; data: unknown }>(
  res: Response,
  onEvent: (e: T) => void,
): Promise<void> {
  if (!res.ok || !res.body) {
    await json(res);
    return;
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let event = "";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (event && data) onEvent({ event, data: JSON.parse(data) } as T);
    }
  }
}
