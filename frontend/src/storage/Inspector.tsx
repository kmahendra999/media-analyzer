import { useEffect, useState } from "react";
import { type Drive, fmtSize, type GraphNode, type Issue, SECRET_MASK, storage } from "../api";
import { FolderBrowser } from "../FolderBrowser";
import { Icon } from "../icons";
import { NODE_SPECS } from "./nodes";

interface Props {
  workflowId: number;
  node: GraphNode;
  issues: Issue[];
  onChange: (node: GraphNode) => void;
  onDelete: () => void;
}

type Cfg = Record<string, unknown>;

export function Inspector({ workflowId, node, issues, onChange, onDelete }: Props) {
  const spec = NODE_SPECS[node.type];
  const cfg = node.config;
  const set = (patch: Cfg) => onChange({ ...node, config: { ...cfg, ...patch } });
  const str = (k: string) => String(cfg[k] ?? "");
  const [test, setTest] = useState<{ busy: boolean; ok?: boolean; message?: string } | null>(null);

  useEffect(() => setTest(null), [node.id]);

  const runTest = async () => {
    setTest({ busy: true });
    try {
      const r = await storage.test(workflowId, node);
      setTest({ busy: false, ok: r.ok, message: r.message });
      if (r.ok && r.host_fingerprint && !cfg.host_fingerprint) set({ host_fingerprint: r.host_fingerprint });
    } catch (e) {
      setTest({ busy: false, ok: false, message: (e as Error).message });
    }
  };

  const isStorage = ["folder", "drive", "sftp", "s3"].includes(node.type);

  return (
    <aside className="inspector">
      <header>
        <span className={`snode-icon group-${spec.group.toLowerCase()}`}>
          <Icon name={spec.icon} size={18} />
        </span>
        <div>
          <h2>{spec.label}</h2>
          <div className="muted small">{spec.hint}</div>
        </div>
      </header>

      {issues.map((i, n) => (
        <div key={n} className={`banner ${i.level === "error" ? "banner-error" : "banner-warn"}`}>
          {i.message}
        </div>
      ))}

      <label className="field">
        <span>Name on the canvas</span>
        <input value={node.title ?? ""} placeholder={spec.label} onChange={(e) => onChange({ ...node, title: e.target.value || undefined })} />
      </label>

      {node.type === "library" && (
        <fieldset className="field">
          <legend>What to send</legend>
          <label className="radio">
            <input type="radio" checked={str("content") !== "previews"} onChange={() => set({ content: "originals" })} />
            <span>
              Original files
              <small>Every photo, video, recording and document in the library, as is.</small>
            </span>
          </label>
          <label className="radio">
            <input type="radio" checked={str("content") === "previews"} onChange={() => set({ content: "previews" })} />
            <span>
              Thumbnails &amp; previews
              <small>Small stand-ins that keep a copy browsable on a device with little space: 640px thumbnails for photos and videos, 720p copies of videos that have one, originals for audio and documents.</small>
            </span>
          </label>
        </fieldset>
      )}

      {node.type === "folder" && <FolderField path={str("path")} onChange={(path) => set({ path })} />}

      {node.type === "drive" && <DriveFields cfg={cfg} set={set} />}

      {node.type === "sftp" && (
        <>
          <div className="field-row">
            <label className="field grow">
              <span>Server</span>
              <input value={str("host")} onChange={(e) => set({ host: e.target.value })} placeholder="backup.example.org" spellCheck={false} />
            </label>
            <label className="field narrow">
              <span>Port</span>
              <input type="number" value={str("port") || 22} onChange={(e) => set({ port: Number(e.target.value) || 22 })} />
            </label>
          </div>
          <label className="field">
            <span>User name</span>
            <input value={str("username")} onChange={(e) => set({ username: e.target.value })} spellCheck={false} autoComplete="off" />
          </label>
          <label className="field">
            <span>Password {str("key_path") && <em className="muted">(or the key's passphrase)</em>}</span>
            <SecretInput value={str("password")} onChange={(v) => set({ password: v })} />
          </label>
          <label className="field">
            <span>Private key file <em className="muted">(optional, instead of a password)</em></span>
            <input value={str("key_path")} onChange={(e) => set({ key_path: e.target.value })} placeholder="~/.ssh/id_ed25519" spellCheck={false} />
          </label>
          <label className="field">
            <span>Folder on the server</span>
            <input value={str("path")} onChange={(e) => set({ path: e.target.value })} placeholder="/backups/media-analyzer" spellCheck={false} />
          </label>
          {str("host_fingerprint") && (
            <div className="muted small">
              Server identity recorded: <code>{str("host_fingerprint")}</code>. You'll be warned if it ever changes.{" "}
              <button className="link" onClick={() => set({ host_fingerprint: "" })}>Forget</button>
            </div>
          )}
        </>
      )}

      {node.type === "s3" && (
        <>
          <label className="field">
            <span>Bucket</span>
            <input value={str("bucket")} onChange={(e) => set({ bucket: e.target.value })} spellCheck={false} />
          </label>
          <label className="field">
            <span>Folder inside the bucket <em className="muted">(optional)</em></span>
            <input value={str("prefix")} onChange={(e) => set({ prefix: e.target.value })} placeholder="media-analyzer" spellCheck={false} />
          </label>
          <label className="field">
            <span>Access key</span>
            <input value={str("access_key")} onChange={(e) => set({ access_key: e.target.value })} spellCheck={false} autoComplete="off" />
          </label>
          <label className="field">
            <span>Secret key</span>
            <SecretInput value={str("secret_key")} onChange={(v) => set({ secret_key: v })} />
          </label>
          <div className="field-row">
            <label className="field grow">
              <span>Endpoint <em className="muted">(empty for AWS)</em></span>
              <input value={str("endpoint")} onChange={(e) => set({ endpoint: e.target.value })} placeholder="https://s3.eu-central-003.backblazeb2.com" spellCheck={false} />
            </label>
            <label className="field narrow">
              <span>Region</span>
              <input value={str("region")} onChange={(e) => set({ region: e.target.value })} placeholder="auto" spellCheck={false} />
            </label>
          </div>
        </>
      )}

      {node.type === "filter" && <FilterFields cfg={cfg} set={set} />}

      {node.type === "compress" && (
        <>
          <fieldset className="field">
            <legend>Direction</legend>
            <label className="radio">
              <input type="radio" checked={str("mode") !== "decompress"} onChange={() => set({ mode: "compress" })} />
              <span>Compress <small>Files get a .zst ending.</small></span>
            </label>
            <label className="radio">
              <input type="radio" checked={str("mode") === "decompress"} onChange={() => set({ mode: "decompress" })} />
              <span>Decompress <small>Unpacks .zst files when restoring; other files pass through.</small></span>
            </label>
          </fieldset>
          {str("mode") !== "decompress" && (
            <label className="field">
              <span>Effort</span>
              <select value={str("level") || "balanced"} onChange={(e) => set({ level: e.target.value })}>
                <option value="fast">Fast</option>
                <option value="balanced">Balanced</option>
                <option value="small">Smallest files (slow)</option>
              </select>
            </label>
          )}
          <p className="muted small">Photos, videos and audio are already compressed and won't get smaller; documents and text do.</p>
        </>
      )}

      {node.type === "encrypt" && (
        <>
          <fieldset className="field">
            <legend>Direction</legend>
            <label className="radio">
              <input type="radio" checked={str("mode") !== "decrypt"} onChange={() => set({ mode: "encrypt" })} />
              <span>Encrypt <small>Files get an .enc ending and can only be opened with the passphrase.</small></span>
            </label>
            <label className="radio">
              <input type="radio" checked={str("mode") === "decrypt"} onChange={() => set({ mode: "decrypt" })} />
              <span>Decrypt <small>Unlocks .enc files when restoring; other files pass through.</small></span>
            </label>
          </fieldset>
          <label className="field">
            <span>Passphrase</span>
            <SecretInput value={str("passphrase")} onChange={(v) => set({ passphrase: v })} />
          </label>
          {str("mode") !== "decrypt" && (
            <div className="banner banner-warn">
              Keep the passphrase somewhere safe. Without it the encrypted files cannot be recovered by anyone, including Media Analyzer.
            </div>
          )}
          <p className="muted small">
            AES-256-GCM, key derived with scrypt. Files can also be unlocked without Media Analyzer:{" "}
            <code>python -m media_analyzer.storage.vault decrypt file.enc file</code>
          </p>
        </>
      )}

      {isStorage && (
        <div className="field">
          <button className="btn" onClick={runTest} disabled={test?.busy}>
            {test?.busy ? <span className="spinner" /> : <Icon name="check" size={15} />} Test connection
          </button>
          {test && !test.busy && <div className={`banner ${test.ok ? "banner-ok" : "banner-error"}`}>{test.message}</div>}
        </div>
      )}

      <div className="inspector-foot">
        <button className="btn btn-danger" onClick={onDelete}>
          <Icon name="trash" size={15} /> Remove node
        </button>
      </div>
    </aside>
  );
}

function SecretInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [show, setShow] = useState(false);
  const isMasked = value === SECRET_MASK;
  return (
    <div className="secret">
      <input
        type={show && !isMasked ? "text" : "password"}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onFocus={(e) => {
          if (isMasked) e.target.select();
        }}
        autoComplete="new-password"
        spellCheck={false}
      />
      {!isMasked && value && (
        <button type="button" className="icon-btn small-btn" onClick={() => setShow(!show)} aria-label={show ? "Hide" : "Show"} title={show ? "Hide" : "Show"}>
          <Icon name="eye" size={14} />
        </button>
      )}
      {isMasked && <span className="muted small">saved</span>}
    </div>
  );
}

function FolderField({ path, onChange }: { path: string; onChange: (p: string) => void }) {
  const [browse, setBrowse] = useState(!path);
  return (
    <div className="field">
      <span>Folder</span>
      {browse ? (
        <FolderBrowser path={path} onChange={onChange} />
      ) : (
        <div className="row">
          <input value={path} onChange={(e) => onChange(e.target.value)} spellCheck={false} />
          <button className="btn" type="button" onClick={() => setBrowse(true)}>Browse</button>
        </div>
      )}
    </div>
  );
}

function DriveFields({ cfg, set }: { cfg: Cfg; set: (p: Cfg) => void }) {
  const [drives, setDrives] = useState<Drive[] | null>(null);
  const load = () => storage.drives().then(setDrives, () => setDrives([]));
  useEffect(() => {
    void load();
  }, []);
  const mount = String(cfg.mount ?? "");
  const known = drives?.some((d) => d.path === mount);
  return (
    <>
      <label className="field">
        <span>Drive</span>
        <div className="row">
          <select value={known ? mount : mount ? "__other" : ""} onChange={(e) => e.target.value !== "__other" && set({ mount: e.target.value })}>
            <option value="">Choose a connected drive…</option>
            {drives?.map((d) => (
              <option key={d.path} value={d.path}>
                {d.name}
                {d.free != null ? ` · ${fmtSize(d.free)} free` : ""} ({d.path})
              </option>
            ))}
            {mount && !known && <option value="__other">{mount} (entered manually)</option>}
          </select>
          <button className="icon-btn" type="button" onClick={load} aria-label="Rescan drives" title="Rescan">
            <Icon name="refresh" size={15} />
          </button>
        </div>
      </label>
      <label className="field">
        <span>Mount point <em className="muted">(if the drive isn't listed)</em></span>
        <input value={mount} onChange={(e) => set({ mount: e.target.value })} placeholder="/media/you/BACKUP or E:\" spellCheck={false} />
      </label>
      <label className="field">
        <span>Folder on the drive</span>
        <input value={String(cfg.folder ?? "")} onChange={(e) => set({ folder: e.target.value })} placeholder="Media Analyzer backup" spellCheck={false} />
      </label>
      <p className="muted small">Runs only while the drive is mounted there. If it's unplugged, the step fails instead of writing to the empty folder.</p>
    </>
  );
}

const KINDS: [string, string][] = [["image", "Photos"], ["video", "Videos"], ["audio", "Audio"], ["document", "Documents"]];
const LABELS = ["red", "yellow", "green", "blue", "purple"];

function FilterFields({ cfg, set }: { cfg: Cfg; set: (p: Cfg) => void }) {
  const kinds = (cfg.kinds as string[] | undefined) ?? [];
  const labels = (cfg.labels as string[] | undefined) ?? [];
  const toggle = (key: "kinds" | "labels", list: string[], v: string) =>
    set({ [key]: list.includes(v) ? list.filter((x) => x !== v) : [...list, v] });
  return (
    <>
      <fieldset className="field">
        <legend>Kinds <em className="muted">(none ticked = all)</em></legend>
        <div className="checks">
          {KINDS.map(([k, label]) => (
            <label key={k} className="check">
              <input type="checkbox" checked={kinds.includes(k)} onChange={() => toggle("kinds", kinds, k)} /> {label}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field">
        <span>Only these file types <em className="muted">(comma-separated)</em></span>
        <input value={String(cfg.extensions ?? "")} onChange={(e) => set({ extensions: e.target.value })} placeholder=".jpg, .mp4, .pdf" spellCheck={false} />
      </label>
      <label className="field">
        <span>Newer than <em className="muted">(days)</em></span>
        <input type="number" min={1} value={String(cfg.newer_than_days ?? "")} onChange={(e) => set({ newer_than_days: e.target.value })} placeholder="any age" />
      </label>
      <div className="field-row">
        <label className="field grow">
          <span>Min size (MB)</span>
          <input type="number" min={0} value={String(cfg.min_size_mb ?? "")} onChange={(e) => set({ min_size_mb: e.target.value })} />
        </label>
        <label className="field grow">
          <span>Max size (MB)</span>
          <input type="number" min={0} value={String(cfg.max_size_mb ?? "")} onChange={(e) => set({ max_size_mb: e.target.value })} />
        </label>
      </div>
      <fieldset className="field">
        <legend>From the media library only</legend>
        <label className="field">
          <span>Minimum rating</span>
          <div className="stars" role="group" aria-label="Minimum rating">
            {[1, 2, 3, 4, 5].map((n) => (
              <button key={n} type="button" className={n <= Number(cfg.min_rating ?? 0) ? "on" : ""} onClick={() => set({ min_rating: Number(cfg.min_rating) === n ? 0 : n })} aria-label={`${n} stars`}>
                <Icon name="star" size={18} fill={n <= Number(cfg.min_rating ?? 0)} />
              </button>
            ))}
          </div>
        </label>
        <div className="field">
          <span>Color label</span>
          <div className="labels">
            {LABELS.map((c) => (
              <button key={c} type="button" className={`label-${c} ${labels.includes(c) ? "on" : ""}`} onClick={() => toggle("labels", labels, c)} aria-label={`${c} label`} aria-pressed={labels.includes(c)} />
            ))}
          </div>
        </div>
        <label className="field">
          <span>Tagged with any of <em className="muted">(comma-separated)</em></span>
          <input value={String(cfg.tags ?? "")} onChange={(e) => set({ tags: e.target.value })} placeholder="wedding, client x" />
        </label>
        <p className="muted small">Files from folders carry no rating, label or tags, so these rules exclude them.</p>
      </fieldset>
    </>
  );
}
