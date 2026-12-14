import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import type { Conversation, Folder } from "@/lib/api";
import { useCouncil } from "@/lib/council-store";
import { cn } from "@/lib/utils";
import {
  ChevronRightIcon,
  MessageSquarePlusIcon,
  FolderIcon,
  FolderInputIcon,
  FolderOpenIcon,
  FolderPlusIcon,
  FolderXIcon,
  Loader2Icon,
  MoreHorizontalIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  TrashIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FC, type ReactNode } from "react";

const EXPANDED_KEY = "ai-council:expanded-folders";

function loadExpanded(): Set<string> {
  try {
    return new Set(JSON.parse(localStorage.getItem(EXPANDED_KEY) ?? "[]"));
  } catch {
    return new Set();
  }
}

const rowClass = (active: boolean) =>
  cn(
    "group relative flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-sm",
    active ? "bg-accent text-accent-foreground" : "hover:bg-muted/80 text-foreground/90",
  );

const RowMenu: FC<{ label: string; children: ReactNode }> = ({ label, children }) => (
  <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <button
        type="button"
        aria-label={label}
        onClick={(e) => e.stopPropagation()}
        className="text-muted-foreground hover:text-foreground absolute right-1 flex size-6 items-center justify-center rounded opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100"
      >
        <MoreHorizontalIcon className="size-4" />
      </button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="start" side="right" className="w-48">
      {children}
    </DropdownMenuContent>
  </DropdownMenu>
);

const InlineRename: FC<{ initial: string; onDone: (value: string | null) => void }> = ({ initial, onDone }) => {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.select(), []);
  const finish = (save: boolean) => onDone(save && value.trim() && value.trim() !== initial ? value.trim() : null);
  return (
    <Input
      ref={ref}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => finish(true)}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish(true);
        if (e.key === "Escape") finish(false);
      }}
      className="h-8 text-sm"
      aria-label="New name"
    />
  );
};

const ChatRow: FC<{ chat: Conversation; nested?: boolean }> = ({ chat, nested }) => {
  const active = useCouncil((s) => s.currentId === chat.id && s.openFolderId === null);
  const running = useCouncil((s) => s.runningTurnByConversation[chat.id] !== undefined);
  const folders = useCouncil((s) => s.folders);
  const { openConversation, renameConversation, deleteConversation, moveConversation, continueConversation } =
    useCouncil.getState();
  const [renaming, setRenaming] = useState(false);

  if (renaming) {
    return (
      <div className={cn(nested && "ps-6")}>
        <InlineRename
          initial={chat.title}
          onDone={(title) => {
            setRenaming(false);
            if (title) void renameConversation(chat.id, title);
          }}
        />
      </div>
    );
  }

  return (
    <div className={cn(rowClass(active), nested && "ps-8")}>
      <button type="button" className="min-w-0 flex-1 truncate pe-6 text-left" onClick={() => void openConversation(chat.id)}>
        {chat.title}
      </button>
      {running && <Loader2Icon className="text-muted-foreground absolute right-8 size-3.5 animate-spin" />}
      <RowMenu label={`Options for ${chat.title}`}>
        <DropdownMenuItem onSelect={() => setRenaming(true)}>
          <PencilIcon /> Rename
        </DropdownMenuItem>
        <DropdownMenuItem disabled={running} onSelect={() => void continueConversation(chat.id)}>
          <MessageSquarePlusIcon /> Continue in new chat
        </DropdownMenuItem>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>
            <FolderInputIcon /> Move to folder
          </DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="w-48">
            {folders.length === 0 && <DropdownMenuItem disabled>No folders yet</DropdownMenuItem>}
            {folders.map((f) => (
              <DropdownMenuItem key={f.id} disabled={f.id === chat.folder_id} onSelect={() => void moveConversation(chat.id, f.id)}>
                <FolderIcon /> <span className="truncate">{f.name}</span>
              </DropdownMenuItem>
            ))}
            {chat.folder_id && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => void moveConversation(chat.id, null)}>
                  <FolderXIcon /> Remove from folder
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" onSelect={() => void deleteConversation(chat.id)}>
          <TrashIcon /> Delete
        </DropdownMenuItem>
      </RowMenu>
    </div>
  );
};

const FolderRow: FC<{ folder: Folder; chats: Conversation[]; expanded: boolean; onToggle: () => void }> = ({
  folder,
  chats,
  expanded,
  onToggle,
}) => {
  const active = useCouncil((s) => s.openFolderId === folder.id);
  const { openFolder, newChat, deleteFolder } = useCouncil.getState();
  const [confirming, setConfirming] = useState(false);
  const Icon = expanded ? FolderOpenIcon : FolderIcon;
  const files = folder.attachments.length;
  return (
    <div>
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete “{folder.name}”?</DialogTitle>
            <DialogDescription>
              This removes the folder's instructions
              {files ? ` and its ${files} file${files === 1 ? "" : "s"}` : ""}. Its{" "}
              {chats.length ? `${chats.length} chat${chats.length === 1 ? "" : "s"} are` : "chats are"} kept and move
              to Chats.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                setConfirming(false);
                void deleteFolder(folder.id);
              }}
            >
              Delete folder
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <div className={rowClass(active)}>
        <button type="button" aria-label={expanded ? "Collapse" : "Expand"} onClick={onToggle} className="text-muted-foreground -ms-1 p-0.5">
          <ChevronRightIcon className={cn("size-3.5 transition-transform", expanded && "rotate-90")} />
        </button>
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 pe-6 text-left"
          onClick={() => {
            openFolder(folder.id);
            if (!expanded) onToggle();
          }}
        >
          <Icon className="text-muted-foreground size-4 shrink-0" />
          <span className="truncate">{folder.name}</span>
        </button>
        <RowMenu label={`Options for ${folder.name}`}>
          <DropdownMenuItem onSelect={() => newChat(folder.id)}>
            <PlusIcon /> New chat in folder
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => openFolder(folder.id)}>
            <PencilIcon /> Instructions and files
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onSelect={() => setConfirming(true)}>
            <TrashIcon /> Delete folder…
          </DropdownMenuItem>
        </RowMenu>
      </div>
      {expanded && (
        <div className="flex flex-col gap-0.5 py-0.5">
          {chats.map((c) => (
            <ChatRow key={c.id} chat={c} nested />
          ))}
          {chats.length === 0 && <p className="text-muted-foreground py-1 ps-8 text-xs">No chats yet</p>}
        </div>
      )}
    </div>
  );
};

const SectionLabel: FC<{ children: ReactNode }> = ({ children }) => (
  <p className="text-muted-foreground px-2 pt-3 pb-1 text-[11px] font-medium tracking-wide uppercase">{children}</p>
);

export const Sidebar: FC = () => {
  const conversations = useCouncil((s) => s.conversations);
  const folders = useCouncil((s) => s.folders);
  const currentFolderId = useCouncil((s) => s.conversations.find((c) => c.id === s.currentId)?.folder_id ?? null);
  const { newChat, createFolder, refreshFolders } = useCouncil.getState();
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(loadExpanded);

  useEffect(() => {
    void refreshFolders();
  }, [refreshFolders]);

  // Keep the folder of the open chat expanded.
  useEffect(() => {
    if (currentFolderId && !expanded.has(currentFolderId)) setExpanded((e) => new Set(e).add(currentFolderId));
  }, [currentFolderId, expanded]);

  useEffect(() => {
    try {
      localStorage.setItem(EXPANDED_KEY, JSON.stringify([...expanded]));
    } catch {
      // storage unavailable; expansion just isn't remembered
    }
  }, [expanded]);

  const toggle = (id: string) =>
    setExpanded((e) => {
      const next = new Set(e);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const q = query.trim().toLowerCase();
  const matches = useMemo(
    () => conversations.filter((c) => !q || c.title.toLowerCase().includes(q)),
    [conversations, q],
  );
  const byFolder = (fid: string) => matches.filter((c) => c.folder_id === fid);
  const unfiled = matches.filter((c) => !c.folder_id || !folders.some((f) => f.id === c.folder_id));
  const visibleFolders = folders.filter((f) => !q || f.name.toLowerCase().includes(q) || byFolder(f.id).length > 0);

  return (
    <nav aria-label="Conversations" className="flex flex-col gap-0.5">
      <div className="flex gap-1 pb-1">
        <Button variant="ghost" size="sm" className="flex-1 justify-start gap-2" onClick={() => newChat()}>
          <PlusIcon className="size-4" /> New chat
        </Button>
        <Button variant="ghost" size="sm" className="gap-2" onClick={() => void createFolder()} aria-label="New folder">
          <FolderPlusIcon className="size-4" />
        </Button>
      </div>
      <div className="relative px-0.5 pb-1">
        <SearchIcon className="text-muted-foreground pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2" />
        <Input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search chats"
          aria-label="Search chats"
          className="h-8 ps-8 text-sm"
        />
      </div>

      {visibleFolders.length > 0 && <SectionLabel>Folders</SectionLabel>}
      {visibleFolders.map((f) => (
        <FolderRow key={f.id} folder={f} chats={byFolder(f.id)} expanded={expanded.has(f.id) || !!q} onToggle={() => toggle(f.id)} />
      ))}

      {(unfiled.length > 0 || visibleFolders.length > 0) && <SectionLabel>Chats</SectionLabel>}
      {unfiled.map((c) => (
        <ChatRow key={c.id} chat={c} />
      ))}
      {q && matches.length === 0 && visibleFolders.length === 0 && (
        <p className="text-muted-foreground px-2 py-2 text-sm">No chats match “{query}”.</p>
      )}
    </nav>
  );
};
