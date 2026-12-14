import { create } from "zustand";
import { api, readTurnEvents, type Conversation, type Message, type Speaker, type TurnEvent } from "./api";

const TARGETS_KEY = "ai-council:targets";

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
  currentId: string | null;
  messagesById: Record<string, Message[]>;
  loadingId: string | null;
  runningTurnByConversation: Record<string, string>;
  sendingTo: string | null;
  targets: Speaker[];
  error: string | null;

  refreshConversations: () => Promise<void>;
  newChat: () => void;
  openConversation: (id: string) => Promise<void>;
  renameConversation: (id: string, title: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  setTargets: (targets: Speaker[]) => void;
  send: (text: string) => Promise<void>;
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
        // Replayed turns restart from empty text, then rebuild from the deltas that follow.
        patchMessages(cid, (list) =>
          upsert(list, [e.data.user_message, ...e.data.messages.map((m) => ({ ...m, content: "" }))]),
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

  return {
    conversations: [],
    conversationsLoaded: false,
    currentId: null,
    messagesById: {},
    loadingId: null,
    runningTurnByConversation: {},
    sendingTo: null,
    targets: loadTargets(),
    error: null,

    refreshConversations: async () => {
      const conversations = await api.listConversations();
      set({ conversations, conversationsLoaded: true });
    },

    newChat: () => set({ currentId: null }),

    openConversation: async (id) => {
      set({ currentId: id, loadingId: id });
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

    send: async (rawText) => {
      const { text, targets: mentioned } = parseMentions(rawText);
      const targets = mentioned ?? get().targets;
      let cid = get().currentId;
      set({ sendingTo: cid ?? "new", error: null });
      try {
        if (!cid) {
          const conv = await api.createConversation();
          cid = conv.id;
          set((s) => ({ currentId: conv.id, conversations: [conv, ...s.conversations], messagesById: { ...s.messagesById, [conv.id]: [] } }));
        }
        const res = await api.startTurn(cid, text, targets);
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

    stop: async () => {
      const cid = get().currentId;
      const turnId = cid ? get().runningTurnByConversation[cid] : undefined;
      if (turnId) await api.stopTurn(turnId);
    },

    clearError: () => set({ error: null }),
  };
});
