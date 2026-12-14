import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ACCEPT, contentUrl } from "@/lib/attachments";
import { useCouncil } from "@/lib/council-store";
import { cn } from "@/lib/utils";
import { FileTextIcon, FolderIcon, MessageSquareIcon, PaperclipIcon, PlusIcon, TrashIcon, XIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FC } from "react";

const MAX_TEXT_CHARS = 250_000;

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const FolderPage: FC<{ folderId: string }> = ({ folderId }) => {
  const folder = useCouncil((s) => s.folders.find((f) => f.id === folderId));
  // Select the stable list and filter outside the selector: a selector that builds a new array
  // on every call makes the store think the state changed, and React re-renders forever.
  const conversations = useCouncil((s) => s.conversations);
  const chats = useMemo(() => conversations.filter((c) => c.folder_id === folderId), [conversations, folderId]);
  const { updateFolder, deleteFolder, addFolderFiles, removeFolderFile, newChat, openConversation } =
    useCouncil.getState();

  const [name, setName] = useState(folder?.name ?? "");
  const [instructions, setInstructions] = useState(folder?.instructions ?? "");
  const [saved, setSaved] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  // Reset the form when switching folders.
  useEffect(() => {
    setName(folder?.name ?? "");
    setInstructions(folder?.instructions ?? "");
    setSaved(true);
    setConfirmDelete(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folderId]);

  if (!folder) return null;

  const saveName = () => {
    const trimmed = name.trim();
    if (trimmed && trimmed !== folder.name) void updateFolder(folderId, { name: trimmed });
    else setName(folder.name);
  };
  const saveInstructions = async () => {
    if (instructions !== folder.instructions) await updateFolder(folderId, { instructions });
    setSaved(true);
  };
  const upload = async (files: File[]) => {
    if (!files.length) return;
    setUploading(true);
    await addFolderFiles(folderId, files);
    setUploading(false);
  };

  const used = folder.text_chars;
  const usedPct = Math.min(100, Math.round((used / MAX_TEXT_CHARS) * 100));

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex w-full max-w-2xl flex-col gap-8 px-4 py-8">
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          onBlur={saveName}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          aria-label="Folder name"
          className="h-auto border-transparent px-0 text-2xl font-semibold shadow-none focus-visible:border-input focus-visible:px-2 md:text-2xl"
        />

        <section className="flex flex-col gap-2">
          <div className="flex items-baseline justify-between">
            <h2 className="text-sm font-medium">Instructions</h2>
            <span className="text-muted-foreground text-xs">{saved ? "Saved" : "Unsaved changes"}</span>
          </div>
          <p className="text-muted-foreground text-sm">
            Both models read these before every message in this folder's chats. Describe the project, your goals, the
            tone you want, or anything they should always keep in mind.
          </p>
          <Textarea
            value={instructions}
            onChange={(e) => {
              setInstructions(e.target.value);
              setSaved(false);
            }}
            onBlur={() => void saveInstructions()}
            placeholder="For example: I'm planning a small bakery in Perth. Be practical and cost-conscious, and challenge my assumptions."
            className="min-h-32 text-sm"
          />
        </section>

        <section className="flex flex-col gap-2">
          <div className="flex items-baseline justify-between">
            <h2 className="text-sm font-medium">Files</h2>
            <span className="text-muted-foreground text-xs">
              {used.toLocaleString()} of {MAX_TEXT_CHARS.toLocaleString()} characters
            </span>
          </div>
          <p className="text-muted-foreground text-sm">
            Reference documents and images that every chat in this folder can see. They are sent with each message, so
            keep them focused.
          </p>
          <div className="bg-muted h-1 overflow-hidden rounded-full">
            <div
              className={cn("h-full rounded-full", usedPct > 90 ? "bg-destructive" : "bg-foreground/40")}
              style={{ width: `${usedPct}%` }}
            />
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              void upload([...e.dataTransfer.files]);
            }}
            className={cn(
              "flex flex-col gap-1 rounded-lg border border-dashed p-2",
              dragging ? "border-ring bg-accent/50" : "border-border",
            )}
          >
            {folder.attachments.map((a) => (
              <div key={a.id} className="hover:bg-muted/60 flex items-center gap-3 rounded-md px-2 py-1.5 text-sm">
                {a.kind === "image" ? (
                  <img src={contentUrl(a.id)} alt="" className="size-8 rounded object-cover" />
                ) : (
                  <span className="bg-muted flex size-8 items-center justify-center rounded">
                    <FileTextIcon className="text-muted-foreground size-4" />
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <p className="truncate">{a.name}</p>
                  <p className="text-muted-foreground text-xs">
                    {a.kind === "image" ? "Image" : "Text"} · {formatSize(a.size)}
                    {a.truncated && " · cut off at 100,000 characters"}
                  </p>
                </div>
                <TooltipIconButton tooltip={`Remove ${a.name}`} onClick={() => void removeFolderFile(folderId, a.id)}>
                  <XIcon />
                </TooltipIconButton>
              </div>
            ))}
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              className="text-muted-foreground hover:text-foreground flex items-center justify-center gap-2 rounded-md py-3 text-sm"
            >
              {uploading ? (
                "Uploading…"
              ) : (
                <>
                  <PaperclipIcon className="size-4" />
                  Add files, or drop them here
                </>
              )}
            </button>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept={ACCEPT}
              className="hidden"
              onChange={(e) => {
                void upload([...(e.target.files ?? [])]);
                e.target.value = "";
              }}
            />
          </div>
        </section>

        <section className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">Chats</h2>
            <Button size="sm" onClick={() => newChat(folderId)}>
              <PlusIcon className="size-4" /> New chat in this folder
            </Button>
          </div>
          {chats.length === 0 ? (
            <p className="text-muted-foreground text-sm">
              No chats yet. Start one here, or move an existing chat in from its menu in the sidebar.
            </p>
          ) : (
            <ul className="flex flex-col">
              {chats.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => void openConversation(c.id)}
                    className="hover:bg-muted/60 flex w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm"
                  >
                    <MessageSquareIcon className="text-muted-foreground size-4 shrink-0" />
                    <span className="min-w-0 flex-1 truncate">{c.title}</span>
                    <span className="text-muted-foreground text-xs">{new Date(c.updated_at).toLocaleDateString()}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="border-border flex items-center justify-between gap-3 border-t pt-4">
          <p className="text-muted-foreground text-xs">
            Deleting the folder removes its instructions and files. Its chats are kept and move to Chats.
          </p>
          {confirmDelete ? (
            <div className="flex gap-2">
              <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
                Cancel
              </Button>
              <Button variant="destructive" size="sm" onClick={() => void deleteFolder(folderId)}>
                Delete folder
              </Button>
            </div>
          ) : (
            <Button variant="ghost" size="sm" className="text-destructive" onClick={() => setConfirmDelete(true)}>
              <TrashIcon className="size-4" /> Delete folder
            </Button>
          )}
        </section>
      </div>
    </div>
  );
};

/** Shown above the composer of a new chat that will be created inside a folder. */
export const FolderChip: FC = () => {
  const folder = useCouncil((s) => {
    const fid = s.currentId
      ? s.conversations.find((c) => c.id === s.currentId)?.folder_id
      : s.newChatFolderId;
    return s.folders.find((f) => f.id === fid);
  });
  if (!folder) return null;
  const files = folder.attachments.length;
  return (
    <p className="text-muted-foreground flex items-center justify-center gap-1.5 text-xs">
      <FolderIcon className="size-3" />
      In <span className="text-foreground font-medium">{folder.name}</span>
      {folder.instructions.trim() ? " · instructions apply" : ""}
      {files ? ` · ${files} file${files === 1 ? "" : "s"}` : ""}
    </p>
  );
};
