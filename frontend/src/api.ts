export type Kind = "image" | "video" | "audio" | "document";

export interface Match {
  score: number;
  source: string;
  snippet: string;
  start: number | null;
}

export interface MediaBrief {
  id: number;
  kind: Kind;
  filename: string;
  status: "pending" | "processing" | "done" | "error";
  stage: string | null;
  error: string | null;
  width: number | null;
  height: number | null;
  duration: number | null;
  size: number | null;
  date: string | null;
  added_at: number;
  rating: number;
  color_label: string | null;
  quality: number | null;
  quality_label: string | null;
  has_thumb: boolean;
  blurb: string;
  match?: Match;
}

export interface Tag {
  name: string;
  kind: "tag" | "place";
  source: "ai" | "user";
}

export interface Face {
  id: number;
  person_id: number | null;
  person_name: string | null;
  t: number | null;
  x: number;
  y: number;
  w: number;
  h: number;
  score: number;
}

export interface Scene {
  idx: number;
  start: number;
  end: number;
  color: string | null;
  description: string | null;
}

export interface Segment {
  id: number;
  idx: number;
  start: number;
  end: number;
  speaker: string | null;
  text: string;
  translation: string | null;
}

export interface Detail extends MediaBrief {
  path: string;
  missing: boolean;
  description: string | null;
  summary: string | null;
  ocr_text: string | null;
  language: string | null;
  notes: string;
  exif: Record<string, string | number | { lat: number; lon: number }>;
  colors: { hex: string; pct: number }[];
  meta: Record<string, string | number | boolean | null>;
  peaks: number[];
  warnings: string[];
  tags: Tag[];
  faces: Face[];
  people: { id: number; name: string | null; face_id: number; t: number | null }[];
  scenes: Scene[];
  segments: Segment[];
  translating: boolean;
}

export interface Status {
  app: string;
  backup: { run_id: number; workflow_id: number; name: string; kind: string; percent: number | null } | null;
  total: number;
  pending: number;
  errors: number;
  kinds: Partial<Record<Kind, number>>;
  current: { id: number; filename: string; stage: string | null } | null;
  people: number;
  language_model_ready: boolean;
  models: Record<string, string>;
  languages: Record<string, string>;
}

export interface Person {
  id: number;
  name: string | null;
  label: string;
  media_count: number;
  face_count: number;
  face_id: number;
}

export interface GraphData {
  nodes: { id: string; type: "person" | "tag" | "place"; label: string; count: number; ref: string | number }[];
  edges: { source: string; target: string; weight: number }[];
}

export interface Filters {
  q: string;
  kind: Kind | "";
  tag: string;
  person: number;
  personLabel: string;
  sort: string;
}

async function http<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* keep the generic message */
    }
    throw new Error(message);
  }
  return res.json();
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "content-type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  status: () => http<Status>("/api/status"),
  list: (f: Filters) => {
    const p = new URLSearchParams();
    if (f.q) p.set("q", f.q);
    if (f.kind) p.set("kind", f.kind);
    if (f.tag) p.set("tag", f.tag);
    if (f.person) p.set("person", String(f.person));
    p.set("sort", f.sort);
    return http<{ total: number; items: MediaBrief[] }>(`/api/media?${p}`);
  },
  detail: (id: number, lang: string) => http<Detail>(`/api/media/${id}?lang=${lang}`),
  patch: (id: number, body: Partial<Pick<Detail, "rating" | "color_label" | "notes">>) =>
    http(`/api/media/${id}`, json("PATCH", body)),
  addTag: (id: number, name: string) => http(`/api/media/${id}/tags`, json("POST", { name })),
  removeTag: (id: number, name: string) =>
    http(`/api/media/${id}/tags/${encodeURIComponent(name)}`, { method: "DELETE" }),
  reanalyze: (id: number) => http(`/api/media/${id}/reanalyze`, json("POST")),
  remove: (id: number) => http(`/api/media/${id}`, { method: "DELETE" }),
  translate: (id: number, lang: string) => http(`/api/media/${id}/translate`, json("POST", { lang })),
  importFolder: (path: string) =>
    http<{ added: number; already_known: number }>("/api/import/folder", json("POST", { path })),
  upload: (files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return http<{ added: number; rejected: string[] }>("/api/import/upload", { method: "POST", body: form });
  },
  browse: (path: string) =>
    http<{ path: string; parent: string | null; dirs: { name: string; path: string }[]; media_here: number }>(
      `/api/browse?path=${encodeURIComponent(path)}`,
    ),
  people: () => http<Person[]>("/api/people"),
  renamePerson: (id: number, name: string) => http(`/api/people/${id}`, json("PATCH", { name })),
  mergePerson: (id: number, into: number) => http(`/api/people/${id}/merge`, json("POST", { into })),
  graph: () => http<GraphData>("/api/graph"),
};

export const fileUrl = (id: number) => `/api/media/${id}/file`;
export const thumbUrl = (m: { id: number; status: string }) => `/api/media/${m.id}/thumb?s=${m.status}`;
export const sceneUrl = (id: number, idx: number) => `/api/media/${id}/scene/${idx}`;
export const faceUrl = (faceId: number) => `/api/faces/${faceId}`;
export const vttUrl = (id: number, lang: string) => `/api/media/${id}/subtitles.vtt?lang=${lang}`;

export function fmtTime(sec: number | null | undefined): string {
  if (sec == null || !isFinite(sec)) return "";
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

export function fmtSize(bytes: number | null): string {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** i).toFixed(i > 1 ? 1 : 0)} ${units[i]}`;
}

export function fmtDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }) +
    " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

export const KIND_LABEL: Record<Kind, string> = {
  image: "Photos",
  video: "Videos",
  audio: "Audio",
  document: "Documents",
};

// --- storage workflows ----------------------------------------------------

export type NodeType = "library" | "folder" | "drive" | "sftp" | "s3" | "filter" | "compress" | "encrypt";

export interface GraphNode {
  id: string;
  type: NodeType;
  x: number;
  y: number;
  title?: string;
  config: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  from: string;
  to: string;
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface Issue {
  node: string | null;
  level: "error" | "warning";
  message: string;
}

export interface Schedule {
  kind: "manual" | "interval" | "daily" | "on_connect";
  every_minutes?: number;
  at?: string;
}

export interface RunSummary {
  copied?: number;
  skipped?: number;
  failed?: number;
  bytes?: number;
  seconds?: number;
  ok?: number;
  missing?: number;
  changed?: number;
  error?: string;
}

export type RunStatus = "running" | "done" | "done_with_errors" | "failed" | "cancelled";

export interface RunBrief {
  id: number;
  workflow_id: number;
  kind: "backup" | "verify";
  trigger: "manual" | "schedule";
  status: RunStatus;
  started_at: number;
  finished_at: number | null;
  summary: RunSummary;
}

export interface NodeProgress {
  status: "waiting" | "running" | "done" | "warning" | "error" | "skipped";
  message?: string;
  current?: string;
  copied: number;
  skipped: number;
  failed: number;
  bytes: number;
  done_files: number;
  total_files: number;
  total_bytes: number;
  listed?: number;
}

export interface RunDetail extends RunBrief {
  progress: Record<string, NodeProgress>;
  log: string[];
}

export interface WorkflowBrief {
  id: number;
  name: string;
  updated_at: number;
  schedule: Schedule;
  last_run: RunBrief | null;
  running_run_id: number | null;
}

export interface Workflow extends WorkflowBrief {
  graph: Graph;
  issues: Issue[];
}

export interface Drive {
  path: string;
  name: string;
  fstype?: string;
  free?: number;
  total?: number;
}

export const SECRET_MASK = "\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022";

export const storage = {
  list: () => http<WorkflowBrief[]>("/api/storage/workflows"),
  create: (name?: string) => http<Workflow>("/api/storage/workflows", json("POST", { name })),
  get: (id: number) => http<Workflow>(`/api/storage/workflows/${id}`),
  save: (id: number, body: { name?: string; graph?: Graph; schedule?: Schedule }) =>
    http<Workflow>(`/api/storage/workflows/${id}`, json("PUT", body)),
  remove: (id: number) => http(`/api/storage/workflows/${id}`, { method: "DELETE" }),
  run: (id: number, full = false) => http<{ run_id: number }>(`/api/storage/workflows/${id}/run`, json("POST", { full })),
  verify: (id: number) => http<{ run_id: number }>(`/api/storage/workflows/${id}/verify`, json("POST")),
  runs: (id: number) => http<RunBrief[]>(`/api/storage/workflows/${id}/runs`),
  runDetail: (runId: number) => http<RunDetail>(`/api/storage/runs/${runId}`),
  cancel: (runId: number) => http(`/api/storage/runs/${runId}/cancel`, json("POST")),
  drives: () => http<Drive[]>("/api/storage/drives"),
  test: (id: number, node: GraphNode) =>
    http<{ ok: boolean; message: string; host_fingerprint?: string }>(`/api/storage/workflows/${id}/test`, json("POST", { node })),
};
