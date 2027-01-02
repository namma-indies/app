import { describe, expect, it } from "vitest";
import { dayKnown, formatDayRange, formatTaken } from "../formatWhen";
import { whenText } from "../pairWhere";
import type { Proposal } from "../api";
import { givenDay, givenMonth, givenSeason, givenYear } from "./roughDate";

const NOW = new Date(2027, 0, 10, 9, 30);
const shown = (given: ReturnType<typeof givenDay>) => given && formatTaken(given.local, given.precision, NOW);

describe("a rough date", () => {
  it("reads back as what was said, never as a day nobody gave", () => {
    expect(shown(givenDay("2023-08-05", NOW))).toBe("5 Aug 2023");
    expect(shown(givenMonth(2023, 7, NOW))).toBe("Aug 2023");
    for (const season of ["summer", "monsoon", "autumn"] as const) {
      expect(shown(givenSeason(2023, season, NOW))).toBe(`${season} 2023`);
    }
    expect(shown(givenSeason(2023, "winter", NOW))).toBe("winter 2023–24");
    expect(shown(givenYear(2023, NOW))).toBe("2023");
  });

  it("stays inside a period still running, and refuses one that hasn't begun", () => {
    expect(givenYear(2027, NOW)).toEqual({ local: "2027-01-10T09:30", precision: "year" });
    expect(shown(givenSeason(2026, "winter", NOW))).toBe("winter 2026–27");
    expect(givenSeason(2027, "summer", NOW)).toBeNull();
    expect(givenDay("2027-01-11", NOW)).toBeNull();
  });

  it("is never counted in days", () => {
    expect(dayKnown("month")).toBe(false);
    expect(formatDayRange("2023-04-15", "2026-10-21", NOW, "season", "exact")).toBe("summer 2023 → 21 Oct 2026");
    const pair = (precision?: string) => ({ a: { date: "2023-04-15", date_precision: precision }, b: { date: "2023-04-20" } }) as unknown as Proposal;
    expect(whenText(pair("season"))).toBe("summer 2023 and 2023-04-20");
    expect(whenText(pair())).toContain("5 days apart");
  });
});
