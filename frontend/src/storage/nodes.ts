import type { GraphNode, NodeType } from "../api";

export interface NodeSpec {
  label: string;
  group: "Library" | "Storage" | "Processing";
  icon: string;
  hint: string;
  hasIn: boolean;
  hasOut: boolean;
  defaults: Record<string, unknown>;
  summary: (cfg: Record<string, unknown>) => string;
}

const tail = (p: unknown) => {
  const s = String(p ?? "").replace(/[\\/]+$/, "");
  return s.split(/[\\/]/).pop() || s;
};

export const NODE_SPECS: Record<NodeType, NodeSpec> = {
  library: {
    label: "Media library",
    group: "Library",
    icon: "library",
    hint: "Everything Media Analyzer has indexed",
    hasIn: false,
    hasOut: true,
    defaults: { content: "originals" },
    summary: (c) => (c.content === "previews" ? "Thumbnails & previews" : "Original files"),
  },
  folder: {
    label: "Folder",
    group: "Storage",
    icon: "folder",
    hint: "A folder on this computer or a network share",
    hasIn: true,
    hasOut: true,
    defaults: { path: "" },
    summary: (c) => (c.path ? String(c.path) : "Choose a folder"),
  },
  drive: {
    label: "External drive",
    group: "Storage",
    icon: "drive",
    hint: "USB disk or memory card. Only runs while it is plugged in",
    hasIn: true,
    hasOut: true,
    defaults: { mount: "", folder: "" },
    summary: (c) => (c.mount ? `${tail(c.mount)}${c.folder ? "/" + String(c.folder).replace(/^\/+/, "") : ""}` : "Choose a drive"),
  },
  sftp: {
    label: "SFTP server",
    group: "Storage",
    icon: "server",
    hint: "A server you can reach over SSH",
    hasIn: true,
    hasOut: true,
    defaults: { host: "", port: 22, username: "", password: "", key_path: "", path: "", host_fingerprint: "" },
    summary: (c) => (c.host ? `${c.username ? c.username + "@" : ""}${c.host}` : "Enter the server"),
  },
  s3: {
    label: "Cloud storage",
    group: "Storage",
    icon: "cloud",
    hint: "An S3-compatible bucket (AWS, Backblaze, R2, MinIO…)",
    hasIn: true,
    hasOut: true,
    defaults: { endpoint: "", region: "", bucket: "", prefix: "", access_key: "", secret_key: "" },
    summary: (c) => (c.bucket ? `${c.bucket}${c.prefix ? "/" + c.prefix : ""}` : "Enter the bucket"),
  },
  filter: {
    label: "Filter",
    group: "Processing",
    icon: "filter",
    hint: "Let only some files through",
    hasIn: true,
    hasOut: true,
    defaults: { kinds: [], extensions: "", min_rating: 0, labels: [], tags: "", newer_than_days: "", min_size_mb: "", max_size_mb: "" },
    summary: (c) => {
      const parts: string[] = [];
      const kinds = c.kinds as string[] | undefined;
      if (kinds?.length) parts.push(kinds.map((k) => ({ image: "photos", video: "videos", audio: "audio", document: "documents" })[k] ?? k).join(", "));
      if (Number(c.min_rating)) parts.push(`${c.min_rating}+ stars`);
      if ((c.labels as string[] | undefined)?.length) parts.push(`${(c.labels as string[]).join("/")} label`);
      if (c.tags) parts.push(`tagged ${c.tags}`);
      if (c.extensions) parts.push(String(c.extensions));
      if (c.newer_than_days) parts.push(`last ${c.newer_than_days} days`);
      if (c.min_size_mb || c.max_size_mb) parts.push("by size");
      return parts.length ? parts.join(" · ") : "Everything passes";
    },
  },
  compress: {
    label: "Compression",
    group: "Processing",
    icon: "archive",
    hint: "Shrink files with zstd (documents gain, media barely)",
    hasIn: true,
    hasOut: true,
    defaults: { mode: "compress", level: "balanced" },
    summary: (c) => (c.mode === "decompress" ? "Unpack .zst files" : `zstd · ${c.level ?? "balanced"}`),
  },
  encrypt: {
    label: "Encryption",
    group: "Processing",
    icon: "lock",
    hint: "AES-256, locked with a passphrase",
    hasIn: true,
    hasOut: true,
    defaults: { mode: "encrypt", passphrase: "" },
    summary: (c) => (c.mode === "decrypt" ? "Unlock .enc files" : c.passphrase ? "AES-256 · passphrase set" : "Set a passphrase"),
  },
};

export const GROUPS: NodeSpec["group"][] = ["Library", "Storage", "Processing"];

export const NODE_W = 196;
export const NODE_H = 62;

export function nodeTitle(n: GraphNode): string {
  return n.title || NODE_SPECS[n.type].label;
}

export function makeNode(type: NodeType, x: number, y: number): GraphNode {
  return {
    id: `${type}-${Math.random().toString(36).slice(2, 8)}`,
    type,
    x: Math.round(x),
    y: Math.round(y),
    config: { ...NODE_SPECS[type].defaults },
  };
}

/** Would an edge from `from` to `to` create a loop? */
export function createsCycle(edges: { from: string; to: string }[], from: string, to: string): boolean {
  const stack = [to];
  const seen = new Set<string>();
  while (stack.length) {
    const cur = stack.pop()!;
    if (cur === from) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const e of edges) if (e.from === cur) stack.push(e.to);
  }
  return false;
}
