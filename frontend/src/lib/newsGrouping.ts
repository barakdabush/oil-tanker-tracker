import type { NewsEventResponse } from "@/lib/types";

/**
 * Folds near-duplicate headlines into one story so the ranked list shows distinct news.
 *
 * Two events are the same story when they share the event category, were first seen within
 * SAME_STORY_WINDOW_HOURS of each other, and their headline words overlap by at least
 * SAME_STORY_MIN_OVERLAP (shared words / words in the shorter headline). The thresholds were
 * tuned on live feeds: they merge rewordings of one report ("Fifth violating tanker catches
 * fire in Strait of Hormuz" / "…: Iranian Navy") but keep separate claims about separate
 * incidents ("Iran says 5 tankers hit mines" vs "Iran: three tankers strike mines").
 */
export const SAME_STORY_WINDOW_HOURS = 36;
export const SAME_STORY_MIN_OVERLAP = 0.66;

export interface NewsStory {
  lead: NewsEventResponse;
  duplicates: NewsEventResponse[];
}

// Words that carry no story identity, including the place names every Hormuz headline repeats.
const STOP_WORDS = new Set(
  (
    "a an the of in on at to for and or with by from as is are was were be after over into near off " +
    "says say said its it this that than new more report reports maritime incident strait hormuz"
  ).split(" ")
);

export function headlineWords(headline: string): Set<string> {
  return new Set(
    headline
      .toLowerCase()
      .replace(/[^a-z0-9\s]/g, " ")
      .split(/\s+/)
      .filter((w) => w.length > 2 && !STOP_WORDS.has(w))
      .map((w) => w.replace(/(es|s)$/, ""))
  );
}

function overlap(a: Set<string>, b: Set<string>): number {
  const smaller = Math.min(a.size, b.size);
  if (smaller === 0) return 0;
  let shared = 0;
  for (const w of a) if (b.has(w)) shared++;
  return shared / smaller;
}

/** Groups events in their given (ranked) order; each story's lead is its highest-ranked event. */
export function groupNearDuplicateStories(events: NewsEventResponse[]): NewsStory[] {
  const windowMs = SAME_STORY_WINDOW_HOURS * 3600_000;
  const stories: (NewsStory & { words: Set<string>[] })[] = [];

  for (const ev of events) {
    const words = headlineWords(ev.headline);
    const seenAt = Date.parse(ev.first_seen_at);
    const match = stories.find(
      (s) =>
        s.lead.event_type === ev.event_type &&
        Math.abs(Date.parse(s.lead.first_seen_at) - seenAt) <= windowMs &&
        s.words.some((w) => overlap(w, words) >= SAME_STORY_MIN_OVERLAP)
    );
    if (match) {
      match.duplicates.push(ev);
      match.words.push(words);
    } else {
      stories.push({ lead: ev, duplicates: [], words: [words] });
    }
  }

  return stories.map(({ lead, duplicates }) => ({ lead, duplicates }));
}
