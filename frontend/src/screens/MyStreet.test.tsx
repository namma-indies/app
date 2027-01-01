// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()), getDogs: vi.fn(), getUnmatched: vi.fn(), getDog: vi.fn(),
}));
vi.mock("../capture/geolocate", async (original) => ({
  ...(await original<typeof import("../capture/geolocate")>()), locate: vi.fn(), locateQuietly: vi.fn(),
}));

import { getDog, getDogs, getUnmatched, type Dog, type Sighting, type UnmatchedSighting } from "../api";
import { locate, locateQuietly } from "../capture/geolocate";
import MyStreet from "./MyStreet";

const HERE = { lat: 12.9716, lng: 77.5946 };
const FAR = { lat: 12.9299, lng: 77.5826 };

const dog = (number: number, over: Partial<Dog> = {}): Dog => ({
  id: `d${number}`, name: null, number, species: "dog", first_seen: "2026-03-03", last_seen: "2026-11-12",
  sighting_count: 5, observer_count: 2, seen_by_me: true, observers: [], photos: ["https://x.test/a.webp"],
  ...HERE, precision: "exact", cell_m: null, place: null, tags: [], looks_like: [], company: [], ...over,
});
const loose = (over: Partial<UnmatchedSighting> = {}): UnmatchedSighting => ({
  mine: false, observer: "Priya", day: "2026-11-10", species: "dog", thumb_url: "https://x.test/b.webp",
  ...HERE, precision: "area", cell_m: 1000, place: "Ulsoor, Bengaluru", ...over,
});
const own = (at: { lat: number; lng: number }, captured_at: string) =>
  ({ id: captured_at, captured_at, attrs: {}, photos: [], geo_accuracy_m: 5, ...at }) as unknown as Sighting;

function show(dogs: Dog[], unmatched: UnmatchedSighting[] = [], mine: Sighting[] = []) {
  vi.mocked(getDogs).mockResolvedValue({ dogs, propose_min: 0.4 });
  vi.mocked(getUnmatched).mockResolvedValue({ sightings: unmatched });
  render(<MyStreet own={mine} onUnauthorized={() => {}} />);
}

beforeEach(() => { vi.mocked(locateQuietly).mockResolvedValue(HERE); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("my street", () => {
  it("shows each animal around you once, and leaves out the far ones", async () => {
    show([dog(1), dog(2, FAR)]);
    expect(await screen.findByText("1 INDIE AROUND YOU")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /open their page/ })).toHaveLength(1);
    expect(screen.getByText("NO. 001")).toBeInTheDocument();
  });

  it("keeps unmatched sightings apart and out of the count", async () => {
    show([dog(1)], [loose(), loose(), loose(FAR)]);
    expect(await screen.findByText("1 INDIE AROUND YOU")).toBeInTheDocument();
    expect(screen.getByText("NOT MATCHED YET · 2 SIGHTINGS")).toBeInTheDocument();
    expect(screen.getByText(/or one of those above/)).toBeInTheDocument();
  });

  it("shows a rough date as rough, never as a day", async () => {
    show([dog(1, { last_seen: "2023-04-15", last_seen_precision: "season" })],
      [loose({ day: "2022-07-01", date_precision: "year" })]);
    expect(await screen.findByText(/last seen summer 2023/)).toBeInTheDocument();
    expect(screen.getByText(/^2022 · Priya/)).toBeInTheDocument();
  });

  it("falls back to where you last logged an animal, and says so", async () => {
    vi.mocked(locateQuietly).mockResolvedValue(null);
    show([dog(1), dog(2, FAR)], [], [own(HERE, "2026-01-01T00:00:00Z"), own(FAR, "2026-11-01T00:00:00Z")]);
    expect(await screen.findByText("1 INDIE AROUND YOUR LAST SIGHTING")).toBeInTheDocument();
    expect(screen.getByText("NO. 002")).toBeInTheDocument();
    expect(screen.queryByText(/ m away/)).not.toBeInTheDocument();
  });

  it("asks for the location only when tapped", async () => {
    vi.mocked(locateQuietly).mockResolvedValue(null);
    vi.mocked(locate).mockResolvedValue({ ok: true, ...HERE, accuracy: 10, stale: false });
    show([dog(1)]);
    const button = await screen.findByRole("button", { name: "Use where I am now" });
    expect(locate).not.toHaveBeenCalled();
    await userEvent.click(button);
    expect(await screen.findByText("1 INDIE AROUND YOU")).toBeInTheDocument();
  });

  it("says how to turn location back on when it was refused", async () => {
    vi.mocked(locateQuietly).mockResolvedValue(null);
    vi.mocked(locate).mockResolvedValue({ ok: false, reason: "denied" });
    show([]);
    await userEvent.click(await screen.findByRole("button", { name: "Use where I am now" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Location is turned off");
  });

  it("opens an animal's page and comes back here", async () => {
    vi.mocked(getDog).mockResolvedValue({ ...dog(1), sightings: [] });
    show([dog(1)]);
    await userEvent.click(await screen.findByRole("button", { name: "NO. 001: open their page" }));
    await userEvent.click(await screen.findByRole("button", { name: "← My street" }));
    expect(screen.getByText("1 INDIE AROUND YOU")).toBeInTheDocument();
  });

  it("offers another try when it cannot load", async () => {
    show([dog(1)]);
    cleanup();
    vi.mocked(getUnmatched).mockRejectedValueOnce(new Error("offline"));
    render(<MyStreet own={[]} onUnauthorized={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("1 INDIE AROUND YOU")).toBeInTheDocument();
  });
});
