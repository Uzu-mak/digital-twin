// Shared by the public Reading & goals section and the private manage page.

export type EntryKind = "paper" | "goal";
export type PaperStatus = "read" | "reading" | "to_read";
export type GoalStatus = "planned" | "in_progress" | "achieved";

export interface JournalEntry {
  id: string;
  kind: EntryKind;
  title: string;
  status: PaperStatus | GoalStatus;
  authors: string | null;
  year: number | null;
  url: string | null;
  date: string | null; // paper: when read; goal: target (YYYY, YYYY-MM or YYYY-MM-DD)
  note: string | null; // paper: takeaway; goal: why and how
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface Journal {
  papers: JournalEntry[];
  goals: JournalEntry[];
}

export const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/$/, "");

export const STATUS_LABEL: Record<string, string> = {
  read: "Read",
  reading: "Reading now",
  to_read: "Up next",
  planned: "Planned",
  in_progress: "In progress",
  achieved: "Achieved",
};

export const PAPER_STATUSES: PaperStatus[] = ["read", "reading", "to_read"];
export const GOAL_STATUSES: GoalStatus[] = ["planned", "in_progress", "achieved"];

export function safeUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}

// "2026" -> "2026", "2026-06" -> "Jun 2026", "2026-06-14" -> "Jun 14, 2026"
export function formatPartialDate(value: string | null): string | null {
  if (!value) return null;
  const [year, month, day] = value.split("-").map(Number);
  if (!year) return value;
  if (!month) return String(year);
  const date = new Date(Date.UTC(year, month - 1, day || 1));
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    ...(day ? { day: "numeric" } : {}),
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

export function normalizeJournal(value: unknown): Journal {
  const v = (value ?? {}) as Partial<Journal>;
  return {
    papers: Array.isArray(v.papers) ? v.papers : [],
    goals: Array.isArray(v.goals) ? v.goals : [],
  };
}
