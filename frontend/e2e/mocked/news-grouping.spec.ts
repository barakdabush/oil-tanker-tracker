import { test, expect } from "@playwright/test";
import { groupNearDuplicateStories } from "../../src/lib/newsGrouping";
import type { NewsEventResponse } from "../../src/lib/types";

function ev(id: number, headline: string, firstSeen: string, eventType = "chokepoint_attack"): NewsEventResponse {
  return { id, headline, first_seen_at: firstSeen, event_type: eventType } as NewsEventResponse;
}

test.describe("News story grouping", () => {
  test("folds a reworded report into its higher-ranked lead", () => {
    const stories = groupNearDuplicateStories([
      ev(1, "Fifth violating tanker catches fire in Strait of Hormuz", "2026-12-14T09:31:00Z"),
      ev(2, "Iran says 5 tankers hit naval mines in Strait of Hormuz", "2026-12-13T09:55:00Z"),
      ev(3, "Fifth violating tanker catches fire in Strait of Hormuz: Iranian Navy", "2026-12-14T05:59:00Z"),
    ]);
    expect(stories.map((s) => s.lead.id)).toEqual([1, 2]);
    expect(stories[0].duplicates.map((d) => d.id)).toEqual([3]);
  });

  test("keeps separate incidents, other categories and far-apart days apart", () => {
    const stories = groupNearDuplicateStories([
      ev(1, "Iran says 5 tankers hit naval mines in Strait of Hormuz", "2026-12-13T09:55:00Z"),
      ev(2, "Iran: three tankers strike mines in Strait of Hormuz", "2026-12-13T09:47:00Z"),
      ev(3, "Fifth violating tanker catches fire in Strait of Hormuz", "2026-12-14T09:31:00Z"),
      ev(4, "Fifth violating tanker catches fire in Strait of Hormuz", "2026-12-14T09:00:00Z", "geopolitical_escalation"),
      ev(5, "Fifth violating tanker catches fire in Strait of Hormuz", "2026-12-18T09:31:00Z"),
    ]);
    expect(stories).toHaveLength(5);
  });
});
