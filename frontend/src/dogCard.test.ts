import { describe, expect, it } from "vitest";
import { cardWords, wrap } from "./dogCard";

const dog = {
  name: null, number: 47, first_seen: "2026-03-03", sighting_count: 5, observer_count: 3,
  // What the page also knows, and the card must never say.
  place: "Indiranagar, Bengaluru", lat: 12.9719, lng: 77.6412, observers: ["Priya"], last_seen: "2026-11-12", tags: ["injured"],
};

describe("what the picture says", () => {
  it("gives an unnamed animal their number, and says they have no name yet", () => {
    expect(cardWords(dog)).toEqual({
      title: "NO. 047", unnamed: "Still waiting for a name.",
      facts: ["Known since March 2026.", "Seen 5 times by 3 people."], line: null,
    });
  });

  it("does not name a month nobody gave", () => {
    const since = (first_seen_precision: "month" | "season" | "year") =>
      cardWords({ ...dog, first_seen: "2023-04-15", first_seen_precision }).facts[0];
    expect(since("month")).toBe("Known since April 2023.");
    expect(since("season")).toBe("Known since summer 2023.");
    expect(since("year")).toBe("Known since 2023.");
  });

  it("uses a settled name", () => {
    expect(cardWords({ ...dog, name: "Kaju" })).toMatchObject({ title: "Kaju", unnamed: null });
  });

  it("never says where, who, which day or how they are", () => {
    expect(JSON.stringify(cardWords(dog))).not.toMatch(/Indiranagar|Bengaluru|12\.9|77\.6|Priya|Nov|injured/);
  });

  it("reads properly for one sighting by one person", () => {
    expect(cardWords({ ...dog, sighting_count: 1, observer_count: 1 }).facts).toEqual(["Known since March 2026.", "Seen once."]);
  });

  it("tidies the line someone writes", () => {
    expect(cardWords(dog, "  fond of\n rusk ").line).toBe("fond of rusk");
    expect(cardWords(dog, "   ").line).toBeNull();
  });
});

describe("wrapping", () => {
  const measure = (s: string) => s.length;
  it("breaks between words, and inside one only when it must", () => {
    expect(wrap("fond of rusk", 7, measure)).toEqual(["fond of", "rusk"]);
    expect(wrap("a bbbbbbbb", 4, measure)).toEqual(["a", "bbbb", "bbbb"]);
  });
});
