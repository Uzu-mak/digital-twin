"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, LogOut, Pencil, Plus, Trash2 } from "lucide-react";
import {
  API_BASE,
  GOAL_STATUSES,
  PAPER_STATUSES,
  STATUS_LABEL,
  formatPartialDate,
  normalizeJournal,
  type EntryKind,
  type Journal,
  type JournalEntry,
} from "./journal-types";

// The admin key lives only in this browser tab's session storage and is
// sent as a bearer token. The API compares it with TWIN_ADMIN_TOKEN.
const KEY_STORAGE = "twin-admin-key";

interface Draft {
  kind: EntryKind;
  title: string;
  status: string;
  authors: string;
  year: string;
  url: string;
  date: string;
  note: string;
  tags: string;
}

const emptyDraft = (kind: EntryKind): Draft => ({
  kind,
  title: "",
  status: kind === "paper" ? "read" : "planned",
  authors: "",
  year: "",
  url: "",
  date: "",
  note: "",
  tags: "",
});

const toDraft = (e: JournalEntry): Draft => ({
  kind: e.kind,
  title: e.title,
  status: e.status,
  authors: e.authors ?? "",
  year: e.year ? String(e.year) : "",
  url: e.url ?? "",
  date: e.date ?? "",
  note: e.note ?? "",
  tags: e.tags.join(", "),
});

function readKey(): string {
  try {
    return sessionStorage.getItem(KEY_STORAGE) ?? "";
  } catch {
    return "";
  }
}

function writeKey(value: string | null) {
  try {
    if (value) sessionStorage.setItem(KEY_STORAGE, value);
    else sessionStorage.removeItem(KEY_STORAGE);
  } catch {
    /* private mode: the key lasts until the page reloads */
  }
}

async function errorText(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail))
      return body.detail
        .map((d: { msg?: string }) => (d.msg ?? "").replace(/^Value error, /, ""))
        .filter(Boolean)
        .join(" ");
  } catch {
    /* fall through */
  }
  return `Request failed (${response.status}).`;
}

export default function JournalManager() {
  const [key, setKey] = useState("");
  const [keyInput, setKeyInput] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  const [journal, setJournal] = useState<Journal>({ papers: [], goals: [] });
  const [draft, setDraft] = useState<Draft>(emptyDraft("paper"));
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const load = useCallback(async () => {
    const r = await fetch(`${API_BASE}/journal`, { cache: "no-store" });
    if (r.ok) setJournal(normalizeJournal(await r.json()));
  }, []);

  const verify = useCallback(async (candidate: string) => {
    const r = await fetch(`${API_BASE}/journal/verify`, {
      method: "POST",
      headers: { Authorization: `Bearer ${candidate}` },
    });
    if (!r.ok) throw new Error(await errorText(r));
  }, []);

  useEffect(() => {
    const saved = readKey();
    if (!saved) return;
    verify(saved)
      .then(() => {
        setKey(saved);
        setSignedIn(true);
        return load();
      })
      .catch(() => writeKey(null));
  }, [verify, load]);

  async function signIn(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await verify(keyInput.trim());
      setKey(keyInput.trim());
      writeKey(keyInput.trim());
      setSignedIn(true);
      setKeyInput("");
      await load();
    } catch (e) {
      setMessage({ tone: "error", text: e instanceof Error ? e.message : "Sign-in failed." });
    } finally {
      setBusy(false);
    }
  }

  function signOut() {
    writeKey(null);
    setKey("");
    setSignedIn(false);
    setMessage(null);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    const body = {
      kind: draft.kind,
      title: draft.title,
      status: draft.status,
      authors: draft.kind === "paper" ? draft.authors || null : null,
      year: draft.kind === "paper" && draft.year ? Number(draft.year) : null,
      url: draft.url || null,
      date: draft.date || null,
      note: draft.note || null,
      tags: draft.tags.split(",").map((t) => t.trim()).filter(Boolean),
    };
    const r = await fetch(`${API_BASE}/journal${editing ? `/${editing}` : ""}`, {
      method: editing ? "PUT" : "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
      body: JSON.stringify(body),
    });
    setBusy(false);
    if (r.status === 401) {
      signOut();
      setMessage({ tone: "error", text: "Your admin key was refused. Sign in again." });
      return;
    }
    if (!r.ok) {
      setMessage({ tone: "error", text: await errorText(r) });
      return;
    }
    setMessage({ tone: "ok", text: editing ? "Saved your changes." : `Added "${draft.title}".` });
    setEditing(null);
    setDraft(emptyDraft(draft.kind));
    await load();
  }

  async function remove(entry: JournalEntry) {
    if (!window.confirm(`Remove "${entry.title}"? This can't be undone.`)) return;
    const r = await fetch(`${API_BASE}/journal/${entry.id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${key}` },
    });
    if (!r.ok && r.status !== 404) {
      setMessage({ tone: "error", text: await errorText(r) });
      return;
    }
    if (editing === entry.id) {
      setEditing(null);
      setDraft(emptyDraft(entry.kind));
    }
    setMessage({ tone: "ok", text: `Removed "${entry.title}".` });
    await load();
  }

  function edit(entry: JournalEntry) {
    setEditing(entry.id);
    setDraft(toDraft(entry));
    setMessage(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  const set = (field: keyof Draft) => (event: { target: { value: string } }) =>
    setDraft((d) => ({ ...d, [field]: event.target.value }));

  const statuses = draft.kind === "paper" ? PAPER_STATUSES : GOAL_STATUSES;

  if (!signedIn) {
    return (
      <div className="manage-shell">
        <Link className="text-link" href="/">
          <ArrowLeft aria-hidden="true" size={15} /> Back to the site
        </Link>
        <form className="manage-panel manage-signin" onSubmit={signIn}>
          <p className="eyebrow">PRIVATE</p>
          <h1>Manage reading &amp; goals</h1>
          <p className="manage-help">Enter your admin key (the TWIN_ADMIN_TOKEN set on the API).</p>
          <label className="manage-field">
            <span>Admin key</span>
            <input
              type="password"
              autoComplete="current-password"
              value={keyInput}
              onChange={(e) => setKeyInput(e.target.value)}
              required
            />
          </label>
          {message && <p className={`manage-message is-${message.tone}`} role="alert">{message.text}</p>}
          <button className="button button-primary" type="submit" disabled={busy}>
            {busy ? "Checking…" : "Sign in"}
          </button>
        </form>
      </div>
    );
  }

  const all = [...journal.papers, ...journal.goals];

  return (
    <div className="manage-shell">
      <div className="manage-topbar">
        <Link className="text-link" href="/#reading">
          <ArrowLeft aria-hidden="true" size={15} /> See it on the site
        </Link>
        <button type="button" className="twin-icon-button" onClick={signOut}>
          <LogOut aria-hidden="true" size={14} /> Sign out
        </button>
      </div>

      <form className="manage-panel" onSubmit={save}>
        <p className="eyebrow">{editing ? "EDIT ENTRY" : "NEW ENTRY"}</p>
        <div className="manage-kind" role="group" aria-label="Entry type">
          {(["paper", "goal"] as EntryKind[]).map((kind) => (
            <button
              key={kind}
              type="button"
              className={draft.kind === kind ? "directory-filter active" : "directory-filter"}
              aria-pressed={draft.kind === kind}
              disabled={Boolean(editing)}
              onClick={() => setDraft(emptyDraft(kind))}
            >
              {kind === "paper" ? "Paper I've read" : "Goal"}
            </button>
          ))}
        </div>

        <div className="manage-grid">
          <label className="manage-field manage-wide">
            <span>{draft.kind === "paper" ? "Paper title" : "What I intend to achieve"}</span>
            <input value={draft.title} onChange={set("title")} required maxLength={300} />
          </label>
          {draft.kind === "paper" && (
            <>
              <label className="manage-field">
                <span>Authors</span>
                <input value={draft.authors} onChange={set("authors")} maxLength={300} placeholder="Edge et al." />
              </label>
              <label className="manage-field">
                <span>Year published</span>
                <input value={draft.year} onChange={set("year")} inputMode="numeric" pattern="\d{4}" placeholder="2024" />
              </label>
            </>
          )}
          <label className="manage-field">
            <span>Status</span>
            <select value={draft.status} onChange={set("status")}>
              {statuses.map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABEL[s]}
                </option>
              ))}
            </select>
          </label>
          <label className="manage-field">
            <span>{draft.kind === "paper" ? "When I read it" : "Target date"}</span>
            <input
              value={draft.date}
              onChange={set("date")}
              pattern="\d{4}(-\d{2}(-\d{2})?)?"
              placeholder="2026-11"
              title="2026, 2026-11 or 2026-11-03"
            />
          </label>
          <label className="manage-field manage-wide">
            <span>Link (optional)</span>
            <input value={draft.url} onChange={set("url")} type="url" placeholder="https://arxiv.org/abs/…" maxLength={500} />
          </label>
          <label className="manage-field manage-wide">
            <span>{draft.kind === "paper" ? "My takeaway" : "Why, and how I'll get there"}</span>
            <textarea value={draft.note} onChange={set("note")} rows={4} maxLength={2000} />
          </label>
          <label className="manage-field manage-wide">
            <span>Tags (comma separated)</span>
            <input value={draft.tags} onChange={set("tags")} placeholder="GraphRAG, evaluation" />
          </label>
        </div>

        {message && <p className={`manage-message is-${message.tone}`} role="status">{message.text}</p>}

        <div className="manage-actions">
          <button className="button button-primary" type="submit" disabled={busy}>
            <Plus aria-hidden="true" size={15} /> {busy ? "Saving…" : editing ? "Save changes" : "Add"}
          </button>
          {editing && (
            <button
              className="button button-quiet"
              type="button"
              onClick={() => {
                setEditing(null);
                setDraft(emptyDraft(draft.kind));
              }}
            >
              Cancel
            </button>
          )}
        </div>
      </form>

      <section className="manage-panel" aria-labelledby="manage-list-title">
        <h2 id="manage-list-title">On the site ({all.length})</h2>
        {all.length ? (
          <ul className="manage-list">
            {all.map((entry) => (
              <li key={entry.id} className={editing === entry.id ? "is-editing" : ""}>
                <div>
                  <span className={`journal-status is-${entry.status}`}>
                    {entry.kind === "paper" ? "Paper" : "Goal"} · {STATUS_LABEL[entry.status]}
                  </span>
                  <strong>{entry.title}</strong>
                  {entry.date && <span className="journal-date">{formatPartialDate(entry.date)}</span>}
                </div>
                <div className="manage-row-actions">
                  <button type="button" className="twin-icon-button" onClick={() => edit(entry)}>
                    <Pencil aria-hidden="true" size={13} /> Edit
                  </button>
                  <button type="button" className="twin-icon-button is-danger" onClick={() => remove(entry)}>
                    <Trash2 aria-hidden="true" size={13} /> Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="directory-message">Nothing yet. Add your first paper or goal above.</p>
        )}
      </section>
    </div>
  );
}
