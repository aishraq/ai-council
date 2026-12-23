import { create } from "zustand";
import {
  api,
  readTurnEvents,
  type Conversation,
  type Folder,
  type Message,
  type Mode,
  type Speaker,
  type TurnEvent,
} from "./api";

const TARGETS_KEY = "ai-council:targets";
const MODE_KEY = "ai-council:mode";
const LEAD_KEY = "ai-council:lead";
const WEB_KEY = "ai-council:web";
const MODES: Mode[] = ["independent", "brainstorm", "debate", "council", "research"];

function load<T>(key: string, valid: (v: unknown) => v is T, fallback: T): T {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null");
    if (valid(saved)) return saved;
  } catch {
    // storage unavailable or malformed; fall through to the default
  }
  return fallback;
}

function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // storage unavailable; the choice still applies for this session
  }
}

const isMode = (v: unknown): v is Mode => MODES.includes(v as Mode);
const isSpeaker = (v: unknown): v is Speaker => v === "claude" || v === "gpt";

function loadTargets(): Speaker[] {
  try {
    const saved = JSON.parse(localStorage.getItem(TARGETS_KEY) ?? "null");
    if (Array.isArray(saved) && saved.length && saved.every((s) => s === "claude" || s === "gpt")) {
      return saved;
    }
  } catch {
    // storage unavailable or malformed; fall through to the default
  }
  return ["claude", "gpt"];
}

/** A leading @gpt / @claude / @both overrides the composer's target picker for one message. */
export function parseMentions(text: string): { text: string; targets: Speaker[] | null } {
  const match = text.match(/^\s*((?:@(?:gpt|claude|both)\b[\s,]*)+)/i);
  if (!match) return { text, targets: null };
  const names = match[1].toLowerCase().match(/@(gpt|claude|both)/g) ?? [];
  const targets = new Set<Speaker>();
  for (const name of names) {
    if (name === "@both") {
      targets.add("claude");
      targets.add("gpt");
    } else {
      targets.add(name.slice(1) as Speaker);
    }
  }
  const rest = text.slice(match[0].length).trim();
  return { text: rest || text.trim(), targets: [...targets] };
}

type CouncilState = {
  conversations: Conversation[];
  conversationsLoaded: boolean;
  folders: Folder[];
  /** When set, the main area shows this folder's page instead of a chat. */
  openFolderId: string | null;
  /** The folder a new (not yet sent) chat will be created in. */
  newChatFolderId: string | null;
  /** The conversation currently being summarised into a new one. */
  continuingId: string | null;
  currentId: string | null;
  messagesById: Record<string, Message[]>;
  loadingId: string | null;
  runningTurnByConversation: Record<string, string>;
  sendingTo: string | null;
  targets: Speaker[];
  mode: Mode;
  lead: Speaker;
  web: boolean;
  error: string | null;

  refreshConversations: () => Promise<void>;
  refreshFolders: () => Promise<void>;
  newChat: (folderId?: string | null) => void;
  openFolder: (id: string) => void;
  createFolder: (name?: string) => Promise<void>;
  updateFolder: (id: string, changes: { name?: string; instructions?: string }) => Promise<void>;
  deleteFolder: (id: string) => Promise<void>;
  addFolderFiles: (id: string, files: File[]) => Promise<void>;
  removeFolderFile: (id: string, attachmentId: string) => Promise<void>;
  moveConversation: (id: string, folderId: string | null) => Promise<void>;
  continueConversation: (id: string) => Promise<void>;
  openConversation: (id: string) => Promise<void>;
  renameConversation: (id: string, title: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  setTargets: (targets: Speaker[]) => void;
  setMode: (mode: Mode) => void;
  setLead: (lead: Speaker) => void;
  setWeb: (web: boolean) => void;
  send: (text: string, attachmentIds?: string[]) => Promise<void>;
  setError: (error: string) => void;
  regenerateTurn: () => Promise<void>;
  startResearch: (briefId: string) => Promise<void>;
  discardBrief: () => Promise<void>;
  regenerateMessage: (messageId: string) => Promise<void>;
  stop: () => Promise<void>;
  clearError: () => void;
};

function upsert(list: Message[], incoming: Message[]): Message[] {
  const next = [...list];
  for (const msg of incoming) {
    const i = next.findIndex((m) => m.id === msg.id);
    if (i === -1) next.push(msg);
    else next[i] = msg;
  }
  return next;
}

export const useCouncil = create<CouncilState>((set, get) => {
  const patchMessages = (cid: string, fn: (list: Message[]) => Message[]) =>
    set((s) => ({ messagesById: { ...s.messagesById, [cid]: fn(s.messagesById[cid] ?? []) } }));

  const applyEvent = (cid: string, e: TurnEvent) => {
    switch (e.event) {
      case "turn_started":
        set((s) => ({ runningTurnByConversation: { ...s.runningTurnByConversation, [cid]: e.data.turn_id } }));
        // A (re)started turn drops its old replies; replays then rebuild them from the events that follow.
        patchMessages(cid, (list) =>
          upsert(
            list.filter((m) => !(m.turn_id === e.data.turn_id && m.role === "assistant")),
            [e.data.user_message, ...e.data.messages.map((m) => ({ ...m, content: "", activity: [] }))],
          ),
        );
        break;
      case "message_started":
        patchMessages(cid, (list) => upsert(list, [{ ...e.data.message, content: "", activity: [] }]));
        break;
      case "activity":
        patchMessages(cid, (list) =>
          list.map((m) =>
            m.id === e.data.message_id
              ? {
                  ...m,
                  // Text before a web step was narration; the answer streams in after it.
                  content: e.data.reset ? "" : m.content,
                  activity: [...(m.activity ?? []), { kind: e.data.kind, detail: e.data.detail }],
                }
              : m,
          ),
        );
        break;
      case "delta":
        patchMessages(cid, (list) =>
          list.map((m) => (m.id === e.data.message_id ? { ...m, content: m.content + e.data.text } : m)),
        );
        break;
      case "message_done":
        patchMessages(cid, (list) =>
          list.map((m) =>
            m.id === e.data.message_id
              ? {
                  ...m,
                  content: e.data.content,
                  status: e.data.status,
                  error: e.data.error,
                  model: e.data.model,
                  duration_ms: e.data.duration_ms,
                }
              : m,
          ),
        );
        break;
      case "turn_done":
        set((s) => {
          const running = { ...s.runningTurnByConversation };
          delete running[cid];
          return { runningTurnByConversation: running };
        });
        break;
    }
  };

  const follow = async (cid: string, res: Response) => {
    try {
      await readTurnEvents(res, (e) => applyEvent(cid, e));
    } finally {
      // If the stream broke off early, resync from the server rather than guess.
      if (get().runningTurnByConversation[cid]) {
        const detail = await api.getConversation(cid).catch(() => null);
        if (detail && !detail.running_turn_id) {
          set((s) => {
            const running = { ...s.runningTurnByConversation };
            delete running[cid];
            return { runningTurnByConversation: running, messagesById: { ...s.messagesById, [cid]: detail.messages } };
          });
        }
      }
      void get().refreshConversations();
    }
  };

  /** Start a server-side run for a conversation and follow its events. */
  const run = async (cid: string, start: () => Promise<Response>) => {
    set({ sendingTo: cid, error: null });
    try {
      const res = await start();
      if (!res.ok) {
        await readTurnEvents(res, () => {});
        return;
      }
      set({ sendingTo: null });
      await follow(cid, res);
    } catch (err) {
      set({ error: String(err) });
    } finally {
      set({ sendingTo: null });
    }
  };

  return {
    conversations: [],
    conversationsLoaded: false,
    folders: [],
    openFolderId: null,
    newChatFolderId: null,
    continuingId: null,
    currentId: null,
    messagesById: {},
    loadingId: null,
    runningTurnByConversation: {},
    sendingTo: null,
    targets: loadTargets(),
    mode: load(MODE_KEY, isMode, "independent"),
    lead: load(LEAD_KEY, isSpeaker, "claude"),
    web: load(WEB_KEY, (v): v is boolean => typeof v === "boolean", true),
    error: null,

    refreshConversations: async () => {
      const conversations = await api.listConversations();
      set({ conversations, conversationsLoaded: true });
    },

    refreshFolders: async () => {
      set({ folders: await api.listFolders() });
    },

    newChat: (folderId = null) => set({ currentId: null, openFolderId: null, newChatFolderId: folderId }),

    openFolder: (id) => set({ openFolderId: id }),

    createFolder: async (name = "New folder") => {
      try {
        const folder = await api.createFolder(name);
        await get().refreshFolders();
        set({ openFolderId: folder.id });
      } catch (err) {
        set({ error: String(err) });
      }
    },

    updateFolder: async (id, changes) => {
      try {
        const folder = await api.updateFolder(id, changes);
        set((s) => ({ folders: s.folders.map((f) => (f.id === id ? folder : f)) }));
      } catch (err) {
        set({ error: String(err) });
      }
    },

    deleteFolder: async (id) => {
      try {
        await api.deleteFolder(id);
        set((s) => ({
          openFolderId: s.openFolderId === id ? null : s.openFolderId,
          newChatFolderId: s.newChatFolderId === id ? null : s.newChatFolderId,
        }));
        await Promise.all([get().refreshFolders(), get().refreshConversations()]);
      } catch (err) {
        set({ error: String(err) });
      }
    },

    addFolderFiles: async (id, files) => {
      for (const file of files) {
        try {
          const uploaded = await api.uploadAttachment(file);
          const folder = await api.addFolderFile(id, uploaded.id);
          set((s) => ({ folders: s.folders.map((f) => (f.id === id ? folder : f)) }));
        } catch (err) {
          set({ error: `${file.name}: ${String(err).replace(/^Error: \d+: /, "")}` });
        }
      }
    },

    removeFolderFile: async (id, attachmentId) => {
      try {
        const folder = await api.removeFolderFile(id, attachmentId);
        set((s) => ({ folders: s.folders.map((f) => (f.id === id ? folder : f)) }));
      } catch (err) {
        set({ error: String(err) });
      }
    },

    moveConversation: async (id, folderId) => {
      try {
        const conv = await api.moveConversation(id, folderId);
        set((s) => ({ conversations: s.conversations.map((c) => (c.id === id ? conv : c)) }));
      } catch (err) {
        set({ error: String(err) });
      }
    },

    continueConversation: async (id) => {
      if (get().continuingId) return;
      set({ continuingId: id, error: null });
      try {
        const next = await api.continueConversation(id);
        await get().refreshConversations();
        await get().openConversation(next.id);
      } catch (err) {
        set({ error: `Couldn't continue in a new chat: ${String(err).replace(/^Error: \d+: /, "")}` });
      } finally {
        set({ continuingId: null });
      }
    },

    openConversation: async (id) => {
      set({ currentId: id, loadingId: id, openFolderId: null });
      try {
        const detail = await api.getConversation(id);
        const alreadyFollowing = get().runningTurnByConversation[id] === detail.running_turn_id;
        if (!alreadyFollowing) {
          set((s) => ({ messagesById: { ...s.messagesById, [id]: detail.messages } }));
          if (detail.running_turn_id) {
            // Rejoin a reply that is still generating (e.g. after a page reload).
            const res = await api.turnEvents(detail.running_turn_id);
            if (res.ok) void follow(id, res);
          }
        }
      } catch (err) {
        set({ error: String(err) });
      } finally {
        if (get().loadingId === id) set({ loadingId: null });
      }
    },

    renameConversation: async (id, title) => {
      await api.renameConversation(id, title);
      await get().refreshConversations();
    },

    deleteConversation: async (id) => {
      await api.deleteConversation(id);
      set((s) => {
        const messagesById = { ...s.messagesById };
        delete messagesById[id];
        return { messagesById, currentId: s.currentId === id ? null : s.currentId };
      });
      await get().refreshConversations();
    },

    setTargets: (targets) => {
      if (!targets.length) return;
      try {
        localStorage.setItem(TARGETS_KEY, JSON.stringify(targets));
      } catch {
        // storage unavailable; the choice still applies for this session
      }
      set({ targets });
    },

    setMode: (mode) => {
      save(MODE_KEY, mode);
      set({ mode });
    },

    setLead: (lead) => {
      save(LEAD_KEY, lead);
      set({ lead });
    },

    setWeb: (web) => {
      save(WEB_KEY, web);
      set({ web });
    },

    send: async (rawText, attachmentIds = []) => {
      const { text, targets: mentioned } = parseMentions(rawText);
      const { mode, lead } = get();
      // Research always uses the web.
      const web = mode === "research" || get().web;
      // In the paired modes the first target leads (opens, argues for, or chairs); @mention picks the lead.
      const targets = mode === "independent" ? (mentioned ?? get().targets) : [mentioned?.[0] ?? lead];
      let cid = get().currentId;
      set({ sendingTo: cid ?? "new", error: null });
      try {
        if (!cid) {
          const conv = await api.createConversation(get().newChatFolderId);
          cid = conv.id;
          set((s) => ({ currentId: conv.id, conversations: [conv, ...s.conversations], messagesById: { ...s.messagesById, [conv.id]: [] } }));
        }
        const res = await api.startTurn(cid, text, targets, mode, web, attachmentIds);
        if (!res.ok) {
          await readTurnEvents(res, () => {});
          return;
        }
        set({ sendingTo: null });
        await follow(cid, res);
      } catch (err) {
        set({ error: String(err) });
      } finally {
        set({ sendingTo: null });
      }
    },

    regenerateTurn: async () => {
      const cid = get().currentId;
      if (cid) await run(cid, () => api.regenerateTurn(cid));
    },

    startResearch: async (briefId) => {
      const cid = get().currentId;
      if (cid) await run(cid, () => api.startResearch(cid, briefId));
    },

    discardBrief: async () => {
      const cid = get().currentId;
      if (!cid) return;
      try {
        await api.discardBrief(cid);
        const detail = await api.getConversation(cid);
        set((s) => ({ messagesById: { ...s.messagesById, [cid]: detail.messages } }));
      } catch (err) {
        set({ error: String(err) });
      }
    },

    regenerateMessage: async (messageId) => {
      const cid = get().currentId;
      if (cid) await run(cid, () => api.regenerateMessage(messageId));
    },

    stop: async () => {
      const cid = get().currentId;
      const turnId = cid ? get().runningTurnByConversation[cid] : undefined;
      if (turnId) await api.stopTurn(turnId);
    },

    clearError: () => set({ error: null }),
    setError: (error) => set({ error }),
  };
});
