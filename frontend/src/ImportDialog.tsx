import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { FolderBrowser } from "./FolderBrowser";
import { Icon } from "./icons";

export function ImportDialog({ onClose, onImported }: { onClose: () => void; onImported: () => void }) {
  const [path, setPath] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (work: () => Promise<string>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      setMessage(await work());
      onImported();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const addFolder = () =>
    run(async () => {
      const r = await api.importFolder(path);
      if (r.added === 0 && r.already_known === 0) return "No photos, videos, audio or documents found in that folder.";
      const known = r.already_known ? ` ${r.already_known} already in the library.` : "";
      return `${r.added} ${r.added === 1 ? "file" : "files"} added and queued for analysis.${known}`;
    });

  const upload = (files: File[]) =>
    files.length > 0 &&
    run(async () => {
      const r = await api.upload(files);
      const skipped = r.rejected.length ? ` Skipped (unsupported type): ${r.rejected.join(", ")}.` : "";
      return `${r.added} ${r.added === 1 ? "file" : "files"} added and queued for analysis.${skipped}`;
    });

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" role="dialog" aria-label="Add media" onClick={(e) => e.stopPropagation()}>
        <header>
          <h2>Add media</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </header>

        <section>
          <h3>Index a folder on this computer</h3>
          <p className="muted small">Files are analyzed where they are. Nothing is copied, moved or changed.</p>
          <FolderBrowser path={path} onChange={setPath} onBrowse={setPath} showMediaCount />
          <div className="row between">
            <span />
            <button className="btn btn-primary" onClick={addFolder} disabled={busy || !path}>
              Add this folder
            </button>
          </div>
        </section>

        <section>
          <h3>Or upload files</h3>
          <div
            className={`dropzone ${over ? "over" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setOver(false);
              void upload(Array.from(e.dataTransfer.files));
            }}
          >
            <Icon name="upload" size={22} />
            <span>Drop photos, videos, audio or documents here</span>
            <button className="btn" onClick={() => fileInput.current?.click()} disabled={busy}>
              Choose files
            </button>
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                void upload(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
          </div>
        </section>

        {busy && <div className="banner"><span className="spinner" /> Working…</div>}
        {message && <div className="banner banner-ok">{message}</div>}
        {error && <div className="banner banner-error">{error}</div>}
      </div>
    </div>
  );
}
