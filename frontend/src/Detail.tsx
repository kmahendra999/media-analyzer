import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  type Detail,
  faceUrl,
  fileUrl,
  fmtDate,
  fmtSize,
  fmtTime,
  sceneUrl,
  type Segment,
  vttUrl,
} from "./api";
import { Icon } from "./icons";

const LABELS = ["red", "yellow", "green", "blue", "purple"];
const EXIF_TILES: [string, string][] = [
  ["shutter", "Shutter"],
  ["aperture", "Aperture"],
  ["iso", "ISO"],
  ["focal_length", "Focal length"],
  ["flash", "Flash"],
  ["white_balance", "White balance"],
];

interface Props {
  id: number;
  seekTo: number | null;
  ids: number[];
  languages: Record<string, string>;
  onClose: () => void;
  onNavigate: (id: number) => void;
  onFilterTag: (tag: string) => void;
  onFilterPerson: (id: number, label: string) => void;
  onChanged: () => void;
}

export function DetailView(props: Props) {
  const { id, seekTo, ids, languages, onClose, onNavigate, onChanged } = props;
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [lang, setLang] = useState("");
  const [time, setTime] = useState(0);
  const [showFaces, setShowFaces] = useState(true);
  const [showSubs, setShowSubs] = useState(true);
  const mediaRef = useRef<HTMLMediaElement | null>(null);
  const asked = useRef(new Set<string>());

  const load = useCallback(() => {
    api.detail(id, lang).then(setD, (e: Error) => setError(e.message));
  }, [id, lang]);

  useEffect(() => {
    setD(null);
    setError("");
    setTime(0);
    setLang("");
  }, [id]);

  useEffect(load, [load]);

  // Keep refreshing while analysis or translation is still running.
  const busy = d ? d.status === "pending" || d.status === "processing" || d.translating : false;
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [busy, load]);

  // Ask for a translation the first time a language is picked for this item.
  useEffect(() => {
    if (!d || d.id !== id || !lang || d.translating) return;
    const key = `${id}:${lang}`;
    if (asked.current.has(key) || !d.segments.some((s) => !s.translation)) return;
    asked.current.add(key);
    api.translate(id, lang).then(load, (e: Error) => setError(e.message));
  }, [d, id, lang, load]);

  const pos = ids.indexOf(id);
  const prev = pos > 0 ? ids[pos - 1] : null;
  const next = pos >= 0 && pos < ids.length - 1 ? ids[pos + 1] : null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = ["INPUT", "TEXTAREA"].includes(el.tagName);
      if (e.key === "Escape") {
        if (typing) el.blur();
        else onClose();
        return;
      }
      // Arrow keys belong to the field, dropdown or player that has focus.
      if (typing || ["SELECT", "VIDEO"].includes(el.tagName)) return;
      if (e.key === "ArrowLeft" && prev != null) onNavigate(prev);
      if (e.key === "ArrowRight" && next != null) onNavigate(next);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [prev, next, onClose, onNavigate]);

  const seek = (t: number) => {
    const el = mediaRef.current;
    if (!el) return;
    el.currentTime = t;
    void el.play().catch(() => undefined);
  };

  const mediaEvents = {
    onTimeUpdate: (e: React.SyntheticEvent<HTMLMediaElement>) => setTime(e.currentTarget.currentTime),
    onLoadedMetadata: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      if (seekTo != null) e.currentTarget.currentTime = seekTo;
    },
  };

  // Subtitles reload as translated lines arrive, and their visibility follows the CC toggle.
  const translated = d ? d.segments.filter((s) => s.translation).length : 0;
  useEffect(() => {
    const el = mediaRef.current;
    if (!el || !(el instanceof HTMLVideoElement)) return;
    const apply = () => {
      for (const track of Array.from(el.textTracks)) track.mode = showSubs ? "showing" : "hidden";
    };
    apply();
    el.textTracks.addEventListener("addtrack", apply);
    return () => el.textTracks.removeEventListener("addtrack", apply);
  }, [showSubs, lang, d?.id, d?.segments.length, translated]);

  const update = async (action: Promise<unknown>, affectsList = false) => {
    try {
      await action;
      load();
      if (affectsList) onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="detail" role="dialog" aria-label={d?.filename ?? "Media"}>
      <header className="detail-bar">
        <button className="icon-btn" onClick={onClose} aria-label="Close">
          <Icon name="close" />
        </button>
        <button className="icon-btn" disabled={prev == null} onClick={() => prev != null && onNavigate(prev)} aria-label="Previous">
          <Icon name="left" />
        </button>
        <button className="icon-btn" disabled={next == null} onClick={() => next != null && onNavigate(next)} aria-label="Next">
          <Icon name="right" />
        </button>
        <h1 className="ellipsis">{d?.filename}</h1>
        {d?.kind === "image" && d.faces.length > 0 && (
          <button className={`icon-btn ${showFaces ? "on" : ""}`} onClick={() => setShowFaces(!showFaces)} aria-pressed={showFaces} title="Show faces">
            <Icon name="face" />
          </button>
        )}
        {d?.kind === "video" && d.segments.length > 0 && (
          <button className={`icon-btn ${showSubs ? "on" : ""}`} onClick={() => setShowSubs(!showSubs)} aria-pressed={showSubs} title="Subtitles">
            <Icon name="captions" />
          </button>
        )}
      </header>

      {error && (
        <div className="banner banner-error">
          {error}
          <button className="link" onClick={() => setError("")}>Dismiss</button>
        </div>
      )}

      {d && d.id === id ? (
        <div className="detail-body">
          <div className="stage">
            {d.missing && <div className="banner banner-warn">The original file is no longer at {d.path}.</div>}
            {busy && !d.translating && (
              <div className="banner">
                <span className="spinner" /> {d.status === "pending" ? "Waiting to be analyzed" : (d.stage ?? "Analyzing")}
              </div>
            )}
            {d.status === "error" && <div className="banner banner-error">Analysis failed: {d.error}</div>}

            {d.kind === "image" && (
              <div className="stage-image">
                <div className="image-wrap">
                  <img src={fileUrl(d.id)} alt={d.description ?? d.filename} />
                  {showFaces &&
                    d.faces.map((f) => (
                      <div
                        key={f.id}
                        className="face-box"
                        style={{ left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` }}
                      >
                        <span>{f.person_name ?? `${Math.round(f.score * 100)}%`}</span>
                      </div>
                    ))}
                </div>
              </div>
            )}

            {d.kind === "video" && (
              <>
                <div className="stage-video">
                  <video
                    ref={(el) => {
                      mediaRef.current = el;
                    }}
                    src={fileUrl(d.id)}
                    controls
                    preload="metadata"
                    {...mediaEvents}
                  >
                    {d.segments.length > 0 && (
                      <track key={`${lang}:${translated}`} kind="subtitles" src={`${vttUrl(d.id, lang)}&v=${translated}`} srcLang={lang || d.language || "en"} label="Subtitles" default />
                    )}
                  </video>
                </div>
                {d.scenes.length > 0 && d.duration && (
                  <SceneStrip d={d} time={time} onSeek={seek} />
                )}
              </>
            )}

            {d.kind === "audio" && (
              <AudioStage d={d} time={time} mediaRef={mediaRef} events={mediaEvents} onSeek={seek} />
            )}

            {d.kind === "document" &&
              (d.filename.toLowerCase().endsWith(".pdf") ? (
                <iframe className="stage-doc" src={fileUrl(d.id)} title={d.filename} />
              ) : (
                <pre className="stage-text">{d.ocr_text}</pre>
              ))}

            {d.segments.length > 0 && (
              <Transcript
                d={d}
                time={time}
                lang={lang}
                languages={languages}
                onLang={setLang}
                onSeek={seek}
              />
            )}
          </div>

          <InfoPanel {...props} d={d} onSeek={seek} update={update} />
        </div>
      ) : (
        !error && <div className="empty"><span className="spinner" /></div>
      )}
    </div>
  );
}

function SceneStrip({ d, time, onSeek }: { d: Detail; time: number; onSeek: (t: number) => void }) {
  const total = d.duration ?? 1;
  return (
    <div className="scene-strip" aria-label="Scenes">
      {d.scenes.map((s) => (
        <button
          key={s.idx}
          style={{ flexGrow: s.end - s.start, background: s.color ?? "#444" }}
          className={time >= s.start && time < s.end ? "current" : ""}
          title={`${fmtTime(s.start)}${s.description ? ` · ${s.description}` : ""}`}
          aria-label={`Scene at ${fmtTime(s.start)}`}
          onClick={() => onSeek(s.start)}
        />
      ))}
      <span className="playhead" style={{ left: `${Math.min(100, (time / total) * 100)}%` }} />
    </div>
  );
}

function AudioStage({
  d,
  time,
  mediaRef,
  events,
  onSeek,
}: {
  d: Detail;
  time: number;
  mediaRef: React.RefObject<HTMLMediaElement | null>;
  events: object;
  onSeek: (t: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [playing, setPlaying] = useState(false);
  const total = d.duration ?? 0;

  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth;
    const h = c.clientHeight;
    c.width = w * dpr;
    c.height = h * dpr;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);
    const css = getComputedStyle(c);
    const played = css.getPropertyValue("--accent").trim();
    const rest = css.getPropertyValue("--wave").trim();
    const bars = Math.max(1, Math.floor(w / 4));
    const done = total ? time / total : 0;
    for (let i = 0; i < bars; i++) {
      const a = Math.floor((i / bars) * d.peaks.length);
      const b = Math.max(a + 1, Math.floor(((i + 1) / bars) * d.peaks.length));
      const p = Math.max(...d.peaks.slice(a, b), 0.02);
      const bh = Math.max(2, p * (h - 8));
      ctx.fillStyle = i / bars < done ? played : rest;
      ctx.fillRect(i * 4, (h - bh) / 2, 2.5, bh);
    }
  }, [d.peaks, time, total]);

  const toggle = () => {
    const el = mediaRef.current;
    if (!el) return;
    if (el.paused) void el.play();
    else el.pause();
  };

  return (
    <div className="stage-audio">
      <audio
        ref={(el) => {
          mediaRef.current = el;
        }}
        src={fileUrl(d.id)}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        {...events}
      />
      <canvas
        ref={canvas}
        className="waveform"
        role="slider"
        aria-label="Playback position"
        aria-valuemin={0}
        aria-valuemax={Math.round(total)}
        aria-valuenow={Math.round(time)}
        onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          onSeek(((e.clientX - r.left) / r.width) * total);
        }}
      />
      <div className="audio-controls">
        <button className="play-btn" onClick={toggle} aria-label={playing ? "Pause" : "Play"}>
          <Icon name={playing ? "pause" : "play"} fill={!playing} />
        </button>
        <span className="mono">
          {fmtTime(time)} / {fmtTime(total)}
        </span>
      </div>
    </div>
  );
}

function Transcript({
  d,
  time,
  lang,
  languages,
  onLang,
  onSeek,
}: {
  d: Detail;
  time: number;
  lang: string;
  languages: Record<string, string>;
  onLang: (l: string) => void;
  onSeek: (t: number) => void;
}) {
  const active = d.segments.reduce((acc, s, i) => (s.start <= time ? i : acc), -1);
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const line = (s: Segment) => (lang && s.translation ? s.translation : s.text);
  const speakers = Array.from(new Set(d.segments.map((s) => s.speaker)));
  const original = d.language ? (languages[d.language] ?? d.language.toUpperCase()) : "Original";

  return (
    <section className="transcript">
      <header>
        <h2>Transcript</h2>
        {d.translating && (
          <span className="muted">
            <span className="spinner" /> Translating…
          </span>
        )}
        <label className="select-label">
          <span className="sr-only">Transcript language</span>
          <select value={lang} onChange={(e) => onLang(e.target.value)}>
            <option value="">{original} (spoken)</option>
            {Object.entries(languages)
              .filter(([code]) => code !== d.language)
              .map(([code, name]) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
          </select>
        </label>
        <a className="icon-btn" href={vttUrl(d.id, lang)} download={`${d.filename}.vtt`} title="Download subtitles (.vtt)">
          <Icon name="download" size={16} />
        </a>
      </header>
      <div className="transcript-lines">
        {d.segments.map((s, i) => (
          <button
            key={s.id}
            ref={i === active ? activeRef : undefined}
            className={i === active ? "active" : ""}
            onClick={() => onSeek(s.start)}
          >
            <span className="mono muted">{fmtTime(s.start)}</span>
            {s.speaker && <span className={`speaker speaker-${speakers.indexOf(s.speaker) % 4}`}>{s.speaker}</span>}
            <span>{line(s)}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

function InfoPanel({
  d,
  onSeek,
  update,
  onFilterTag,
  onFilterPerson,
  onClose,
  onChanged,
}: Props & { d: Detail; onSeek: (t: number) => void; update: (a: Promise<unknown>, affectsList?: boolean) => void }) {
  const [tag, setTag] = useState("");
  const [notes, setNotes] = useState(d.notes);
  useEffect(() => setNotes(d.notes), [d.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const facts = [
    fmtSize(d.size),
    d.width ? `${d.width}×${d.height}` : "",
    d.duration ? fmtTime(d.duration) : "",
    d.meta.pages ? `${d.meta.pages} pages` : "",
    d.meta.video_codec ? String(d.meta.video_codec).toUpperCase() : "",
    d.meta.fps ? `${d.meta.fps} fps` : "",
  ].filter(Boolean);
  const about = d.kind === "image" ? d.description : d.summary;
  const tiles = EXIF_TILES.filter(([k]) => d.exif[k] != null);
  const gps = d.exif.gps as { lat: number; lon: number } | undefined;
  const words = d.ocr_text ? d.ocr_text.trim().split(/\s+/).length : 0;
  const described = d.scenes.filter((s) => s.description);

  const submitTag = (e: React.FormEvent) => {
    e.preventDefault();
    if (!tag.trim()) return;
    update(api.addTag(d.id, tag.trim()));
    setTag("");
  };

  const remove = async () => {
    if (!window.confirm(`Remove "${d.filename}" from the library?\n\nThe file itself stays where it is.`)) return;
    await api.remove(d.id);
    onChanged();
    onClose();
  };

  return (
    <aside className="panel">
      <section className="box">
        <h2 className="file-name">{d.filename}</h2>
        <div className="facts">
          {d.quality_label && (
            <span className={`pill q-${d.quality_label.toLowerCase()}`} title={`Technical quality ${Math.round(d.quality ?? 0)}/100 (sharpness, exposure, contrast, resolution)`}>
              {d.quality_label}
            </span>
          )}
          {facts.map((f) => (
            <span key={f}>{f}</span>
          ))}
        </div>
        <div className="muted small">{fmtDate(d.date)}</div>
      </section>

      {about && (
        <section className="box box-accent">
          <h3>{d.kind === "image" ? "AI description" : "Summary"}</h3>
          <p>{about}</p>
        </section>
      )}

      {d.warnings.length > 0 && (
        <section className="box box-warn">
          <h3>Partly analyzed</h3>
          {d.warnings.map((w) => (
            <p key={w} className="small">{w}</p>
          ))}
          <button className="btn" onClick={() => update(api.reanalyze(d.id), true)}>Try again</button>
        </section>
      )}

      <section className="box">
        <h3>Tags</h3>
        <div className="chips">
          {d.tags.map((t) => (
            <span key={t.name} className={`chip ${t.kind === "place" ? "chip-place" : ""}`}>
              <button onClick={() => onFilterTag(t.name)} title={`Show everything tagged “${t.name}”`}>
                {t.kind === "place" && <Icon name="pin" size={12} />}
                {t.name}
              </button>
              <button className="chip-x" onClick={() => update(api.removeTag(d.id, t.name))} aria-label={`Remove tag ${t.name}`}>
                ×
              </button>
            </span>
          ))}
          {d.tags.length === 0 && <span className="muted small">No tags yet</span>}
        </div>
        <form className="row" onSubmit={submitTag}>
          <input value={tag} onChange={(e) => setTag(e.target.value)} placeholder="Add tag…" aria-label="Add tag" />
          <button className="btn" type="submit" disabled={!tag.trim()}>Add</button>
        </form>
      </section>

      {d.people.length > 0 && (
        <section className="box">
          <h3>People</h3>
          <div className="people-row">
            {d.people.map((p) => {
              const label = p.name ?? `Person ${p.id}`;
              return (
                <div key={p.id} className="person-mini">
                  <button onClick={() => onFilterPerson(p.id, label)} title={`Show everything with ${label}`}>
                    <img src={faceUrl(p.face_id)} alt="" />
                    <span className="ellipsis">{label}</span>
                  </button>
                  {p.t != null && (
                    <button className="link small" onClick={() => onSeek(p.t as number)}>
                      at {fmtTime(p.t)}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {(d.exif.camera || tiles.length > 0) && (
        <section className="box">
          <h3>{String(d.exif.camera ?? "Camera")}</h3>
          {d.exif.lens && <div className="muted small">{String(d.exif.lens)}</div>}
          <div className="tiles">
            {tiles.map(([k, label]) => (
              <div key={k} className="tile">
                <span>{label}</span>
                <strong>{String(d.exif[k])}</strong>
              </div>
            ))}
          </div>
          {gps && (
            <div className="muted small">
              <Icon name="pin" size={12} /> {gps.lat.toFixed(5)}, {gps.lon.toFixed(5)}
            </div>
          )}
        </section>
      )}

      {d.kind !== "document" && words > 0 && (
        <details className="box">
          <summary>
            <h3>Detected text ({words} {words === 1 ? "word" : "words"})</h3>
          </summary>
          <p className="pre">{d.ocr_text}</p>
        </details>
      )}

      {described.length > 0 && (
        <section className="box">
          <h3>Scenes</h3>
          <div className="scene-list">
            {described.map((s) => (
              <button key={s.idx} onClick={() => onSeek(s.start)}>
                <img src={sceneUrl(d.id, s.idx)} alt="" loading="lazy" />
                <span>
                  <span className="mono muted">{fmtTime(s.start)}</span> {s.description}
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      {d.colors.length > 0 && (
        <section className="box">
          <h3>Dominant colors</h3>
          <div className="swatches">
            {d.colors.map((c) => (
              <div key={c.hex} title={c.hex}>
                <span style={{ background: c.hex }} />
                <small>{c.pct}%</small>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="box">
        <h3>Rating &amp; label</h3>
        <div className="stars" role="group" aria-label="Rating">
          {[1, 2, 3, 4, 5].map((n) => (
            <button
              key={n}
              className={n <= d.rating ? "on" : ""}
              onClick={() => update(api.patch(d.id, { rating: d.rating === n ? 0 : n }), true)}
              aria-label={`${n} star${n > 1 ? "s" : ""}`}
              aria-pressed={n <= d.rating}
            >
              <Icon name="star" size={20} fill={n <= d.rating} />
            </button>
          ))}
        </div>
        <div className="labels" role="group" aria-label="Color label">
          <button
            className={`label-none ${d.color_label ? "" : "on"}`}
            onClick={() => update(api.patch(d.id, { color_label: null }), true)}
            aria-label="No label"
          />
          {LABELS.map((c) => (
            <button
              key={c}
              className={`label-${c} ${d.color_label === c ? "on" : ""}`}
              onClick={() => update(api.patch(d.id, { color_label: c }), true)}
              aria-label={`${c} label`}
              aria-pressed={d.color_label === c}
            />
          ))}
        </div>
      </section>

      <section className="box">
        <h3>Notes</h3>
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          onBlur={() => notes !== d.notes && update(api.patch(d.id, { notes }))}
          placeholder="Add notes about this item…"
          rows={4}
          aria-label="Notes"
        />
      </section>

      <section className="box">
        <h3>File</h3>
        <div className="muted small path">{d.path}</div>
        <div className="row">
          <button className="btn" onClick={() => update(api.reanalyze(d.id), true)}>
            <Icon name="refresh" size={15} /> Re-analyze
          </button>
          <button className="btn btn-danger" onClick={remove}>
            <Icon name="trash" size={15} /> Remove from library
          </button>
        </div>
      </section>
    </aside>
  );
}
