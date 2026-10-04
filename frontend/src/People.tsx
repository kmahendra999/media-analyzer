import { useEffect, useState } from "react";
import { api, faceUrl, type Person } from "./api";

export function People({ refreshKey, onShow }: { refreshKey: number; onShow: (id: number, label: string) => void }) {
  const [people, setPeople] = useState<Person[] | null>(null);
  const [error, setError] = useState("");

  const load = () => api.people().then(setPeople, (e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, [refreshKey]);

  const act = (p: Promise<unknown>) => p.then(load, (e: Error) => setError(e.message));

  if (error) return <div className="empty">{error}</div>;
  if (!people) return <div className="empty"><span className="spinner" /></div>;
  if (people.length === 0) {
    return (
      <div className="empty">
        <h2>No people yet</h2>
        <p>Faces found in your photos and videos are grouped here automatically.</p>
      </div>
    );
  }

  return (
    <div className="people-grid">
      {people.map((p) => (
        <div key={p.id} className="person-card">
          <button className="person-face" onClick={() => onShow(p.id, p.label)} title={`Show everything with ${p.label}`}>
            <img src={faceUrl(p.face_id)} alt="" />
          </button>
          <input
            key={p.name ?? ""}
            defaultValue={p.name ?? ""}
            placeholder={p.label}
            aria-label={`Name for ${p.label}`}
            onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
            onBlur={(e) => e.target.value.trim() !== (p.name ?? "") && act(api.renamePerson(p.id, e.target.value))}
          />
          <div className="muted small">
            {p.media_count} {p.media_count === 1 ? "item" : "items"}
          </div>
          {people.length > 1 && (
            <select
              value=""
              aria-label={`Merge ${p.label} into another person`}
              onChange={(e) => {
                const into = Number(e.target.value);
                const other = people.find((o) => o.id === into);
                if (other && window.confirm(`Merge ${p.label} into ${other.label}? This cannot be undone.`)) {
                  act(api.mergePerson(p.id, into));
                }
              }}
            >
              <option value="">Same person as…</option>
              {people
                .filter((o) => o.id !== p.id)
                .map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.label}
                  </option>
                ))}
            </select>
          )}
        </div>
      ))}
    </div>
  );
}
