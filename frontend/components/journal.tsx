"use client";

import { useEffect, useState } from "react";
import { ArrowUpRight, BookOpen, MessageSquare, Target } from "lucide-react";
import {
  API_BASE,
  STATUS_LABEL,
  formatPartialDate,
  normalizeJournal,
  safeUrl,
  type Journal as JournalData,
  type JournalEntry,
} from "./journal-types";

type PaperFilter = "all" | "read" | "reading" | "to_read";

const GOAL_STEP: Record<string, number> = { planned: 1, in_progress: 2, achieved: 3 };

function Tags({ tags }: { tags: string[] }) {
  if (!tags.length) return null;
  return (
    <ul className="journal-tags" aria-label="Tags">
      {tags.map((tag) => (
        <li key={tag}>{tag}</li>
      ))}
    </ul>
  );
}

function PaperCard({ paper }: { paper: JournalEntry }) {
  const link = safeUrl(paper.url);
  const when = formatPartialDate(paper.date);
  const byline = [paper.authors, paper.year].filter(Boolean).join(" · ");
  return (
    <article className={`journal-card journal-paper is-${paper.status}`}>
      <div className="journal-card-topline">
        <span className={`journal-status is-${paper.status}`}>{STATUS_LABEL[paper.status] ?? paper.status}</span>
        {when && <span className="journal-date">{paper.status === "read" ? `Read ${when}` : when}</span>}
      </div>
      <h3>
        {link ? (
          <a href={link} target="_blank" rel="noreferrer" className="journal-title-link">
            {paper.title} <ArrowUpRight aria-hidden="true" size={14} />
          </a>
        ) : (
          paper.title
        )}
      </h3>
      {byline && <p className="journal-byline">{byline}</p>}
      {paper.note && (
        <blockquote className="journal-note">
          <span className="journal-note-label">My takeaway</span>
          {paper.note}
        </blockquote>
      )}
      <Tags tags={paper.tags} />
    </article>
  );
}

function GoalCard({ goal }: { goal: JournalEntry }) {
  const link = safeUrl(goal.url);
  const target = formatPartialDate(goal.date);
  const step = GOAL_STEP[goal.status] ?? 1;
  return (
    <article className={`journal-card journal-goal is-${goal.status}`}>
      <div className="journal-card-topline">
        <span className={`journal-status is-${goal.status}`}>{STATUS_LABEL[goal.status] ?? goal.status}</span>
        {target && <span className="journal-date">{goal.status === "achieved" ? `Done ${target}` : `Target ${target}`}</span>}
      </div>
      <h3>{goal.title}</h3>
      <div
        className="journal-progress"
        role="img"
        aria-label={`Stage ${step} of 3: ${STATUS_LABEL[goal.status] ?? goal.status}`}
      >
        {[1, 2, 3].map((n) => (
          <span key={n} className={n <= step ? "is-on" : ""} />
        ))}
      </div>
      {goal.note && <p className="journal-goal-note">{goal.note}</p>}
      {link && (
        <a href={link} target="_blank" rel="noreferrer" className="journal-more">
          More <ArrowUpRight aria-hidden="true" size={13} />
        </a>
      )}
      <Tags tags={goal.tags} />
    </article>
  );
}

export default function Journal() {
  const [data, setData] = useState<JournalData | null>(null);
  const [error, setError] = useState(false);
  const [filter, setFilter] = useState<PaperFilter>("all");

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_BASE}/journal`, { signal: controller.signal })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then((value) => setData(normalizeJournal(value)))
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, []);

  if (error) {
    return <p className="directory-message directory-error" role="status">The reading list is unavailable right now.</p>;
  }
  if (!data) {
    return <p className="journal-loading" role="status">Loading reading list and goals…</p>;
  }

  const counts = {
    all: data.papers.length,
    read: data.papers.filter((p) => p.status === "read").length,
    reading: data.papers.filter((p) => p.status === "reading").length,
    to_read: data.papers.filter((p) => p.status === "to_read").length,
  };
  const papers = filter === "all" ? data.papers : data.papers.filter((p) => p.status === filter);
  const active = data.goals.filter((g) => g.status !== "achieved").length;

  return (
    <div className="journal">
      <div className="journal-column">
        <div className="journal-column-head">
          <h3>
            <BookOpen aria-hidden="true" size={17} strokeWidth={1.7} /> Papers
          </h3>
          <div className="directory-filters" role="group" aria-label="Filter papers">
            {(["all", "read", "reading", "to_read"] as PaperFilter[]).map((key) => (
              <button
                key={key}
                type="button"
                className={filter === key ? "directory-filter active" : "directory-filter"}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {key === "all" ? "All" : STATUS_LABEL[key]} ({counts[key]})
              </button>
            ))}
          </div>
        </div>
        {papers.length ? (
          <div className="journal-list">
            {papers.map((paper) => (
              <PaperCard key={paper.id} paper={paper} />
            ))}
          </div>
        ) : (
          <p className="directory-message">
            {data.papers.length ? "No papers with this status." : "No papers added yet."}
          </p>
        )}
      </div>

      <div className="journal-column">
        <div className="journal-column-head">
          <h3>
            <Target aria-hidden="true" size={17} strokeWidth={1.7} /> Goals
          </h3>
          <span className="journal-count">{active} active</span>
        </div>
        {data.goals.length ? (
          <div className="journal-list">
            {data.goals.map((goal) => (
              <GoalCard key={goal.id} goal={goal} />
            ))}
          </div>
        ) : (
          <p className="directory-message">No goals added yet.</p>
        )}
        <a className="journal-ask" href="#digital-twin">
          <MessageSquare aria-hidden="true" size={15} /> Ask my Digital Twin what I&apos;m reading or working toward
        </a>
      </div>
    </div>
  );
}
