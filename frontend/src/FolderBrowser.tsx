import { useEffect, useState } from "react";
import { api } from "./api";
import { Icon } from "./icons";

type Browse = Awaited<ReturnType<typeof api.browse>>;

/** Lets the user walk the server's folders, since the browser cannot see them itself. */
export function FolderBrowser({
  path,
  onChange,
  onBrowse,
  showMediaCount = false,
}: {
  path: string;
  /** The user navigated somewhere. */
  onChange: (path: string) => void;
  /** Any folder was listed, including the starting one. */
  onBrowse?: (path: string) => void;
  showMediaCount?: boolean;
}) {
  const [typed, setTyped] = useState(path);
  const [dir, setDir] = useState<Browse | null>(null);
  const [error, setError] = useState("");

  const go = (p: string) =>
    api.browse(p).then(
      (b) => {
        setDir(b);
        setTyped(b.path);
        setError("");
        onBrowse?.(b.path);
        if (b.path !== path) onChange(b.path);
      },
      (e: Error) => setError(e.message),
    );

  useEffect(() => {
    void api.browse(path).then(
      (b) => {
        setDir(b);
        setTyped(b.path);
        setError("");
        onBrowse?.(b.path);
      },
      (e: Error) => setError(e.message),
    );
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="folder-browser">
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void go(typed);
        }}
      >
        <input value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Folder path" spellCheck={false} />
        <button className="btn" type="submit">Go</button>
      </form>
      {error && <div className="banner banner-error">{error}</div>}
      <div className="browser">
        {dir?.parent && (
          <button type="button" onClick={() => go(dir.parent as string)}>
            <Icon name="up" size={15} /> Up one level
          </button>
        )}
        {dir?.dirs.map((d) => (
          <button type="button" key={d.path} onClick={() => go(d.path)}>
            <Icon name="folder" size={15} /> {d.name}
          </button>
        ))}
        {dir && dir.dirs.length === 0 && <div className="muted small pad">No subfolders</div>}
      </div>
      {showMediaCount && dir && (
        <div className="muted small">
          {dir.media_here} media {dir.media_here === 1 ? "file" : "files"} directly in this folder; subfolders are included.
        </div>
      )}
    </div>
  );
}
