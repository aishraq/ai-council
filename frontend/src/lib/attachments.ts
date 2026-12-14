import type { AttachmentAdapter, CompleteAttachment, PendingAttachment } from "@assistant-ui/react";
import { api, type Attachment } from "./api";
import { useCouncil } from "./council-store";

/** File types the backend accepts (kept in step with backend/src/council/attachments.py). */
export const ACCEPT = [
  ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf",
  ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".xml",
  ".html", ".htm", ".css", ".log", ".ini", ".cfg", ".rst", ".tex", ".sql",
  ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".c", ".h",
  ".cpp", ".hpp", ".cs", ".swift", ".sh", ".zsh", ".r", ".m", ".scala", ".lua",
].join(",");

export const contentUrl = (id: string) => `/api/attachments/${id}/content`;

const uiType = (a: Pick<Attachment, "kind">) => (a.kind === "image" ? "image" : "document");

/** How a stored attachment appears in assistant-ui (sent messages and the composer). */
export function toUiAttachment(a: Attachment): CompleteAttachment {
  return {
    id: a.id,
    type: uiType(a),
    name: a.name,
    contentType: a.mime,
    status: { type: "complete" },
    content: a.kind === "image" ? [{ type: "image", image: contentUrl(a.id) }] : [],
  };
}

/**
 * Uploads as soon as a file is picked, so an unsupported file is reported straight away rather
 * than when the message is sent. The attachment's id becomes the server's id.
 */
export const councilAttachmentAdapter: AttachmentAdapter = {
  accept: ACCEPT,

  async add({ file }): Promise<PendingAttachment> {
    try {
      const uploaded = await api.uploadAttachment(file);
      return {
        id: uploaded.id,
        type: uiType(uploaded),
        name: uploaded.name,
        contentType: uploaded.mime,
        file,
        status: { type: "requires-action", reason: "composer-send" },
      };
    } catch (err) {
      const message = String(err).replace(/^Error: \d+: /, "");
      useCouncil.getState().setError(`${file.name}: ${message}`);
      throw err;
    }
  },

  async send(attachment): Promise<CompleteAttachment> {
    return {
      ...attachment,
      status: { type: "complete" },
      content: attachment.type === "image" ? [{ type: "image", image: contentUrl(attachment.id) }] : [],
    };
  },

  // Unsent uploads stay on disk unattached; they are tiny and harmless.
  async remove() {},
};
