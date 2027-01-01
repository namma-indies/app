// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../api", async (original) => ({ ...(await original<typeof import("../api")>()), getDog: vi.fn(), getSharePhoto: vi.fn() }));
vi.mock("../dogCard", async (original) => ({ ...(await original<typeof import("../dogCard")>()), drawDogCard: vi.fn() }));
vi.mock("../sharePicture", () => ({ sharePicture: vi.fn() }));

import { getDog, getSharePhoto, type DogPage as Page, type DogPageSighting } from "../api";
import { drawDogCard } from "../dogCard";
import DogPage from "../screens/DogPage";
import { sharePicture } from "../sharePicture";

const sighting = (id: string | null): DogPageSighting => ({
  id, mine: id !== null, observer: id ? null : "Priya", captured_at: id ? "2026-11-12T12:15:00+05:30" : null,
  day: "2026-11-12", place: null, thumb_url: `https://x.test/${id ?? "theirs"}.webp`,
});
const page = (sightings: DogPageSighting[]): Page => ({
  id: "d3", name: null, number: 3, species: "dog", first_seen: "2026-03-03", last_seen: "2026-11-12", sighting_count: 3,
  observer_count: 2, seen_by_me: true, observers: ["Priya"], photos: [], lat: 12.97, lng: 77.64, precision: "exact",
  cell_m: null, place: "Indiranagar, Bengaluru", tags: [], looks_like: [], company: [], sightings,
});

const card = new Blob(["card"]);
beforeEach(() => {
  Object.assign(URL, { createObjectURL: () => "blob:card", revokeObjectURL: () => {} });
  vi.mocked(getSharePhoto).mockResolvedValue(new Blob(["photo"]));
  vi.mocked(drawDogCard).mockResolvedValue(card);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

async function open(sightings: DogPageSighting[]) {
  vi.mocked(getDog).mockResolvedValue(page(sightings));
  render(<DogPage id="d3" onBack={() => {}} onOpen={() => {}} onUnauthorized={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "SHARE THIS DOG" }));
}
const shareButton = () => screen.getByRole("button", { name: "SHARE" });

describe("sharing a dog", () => {
  it("is not offered when every photograph is someone else's", async () => {
    vi.mocked(getDog).mockResolvedValue(page([sighting(null)]));
    render(<DogPage id="d3" onBack={() => {}} onOpen={() => {}} onUnauthorized={() => {}} />);
    await screen.findByText("EVERY SIGHTING");
    expect(screen.queryByRole("button", { name: /SHARE THIS/ })).not.toBeInTheDocument();
  });

  it("offers only your own photographs, and sends the card that was shown", async () => {
    vi.mocked(sharePicture).mockResolvedValue("shared");
    await open([sighting(null), sighting("a"), sighting("b")]);
    expect(screen.getAllByRole("button", { name: /^Photograph/ })).toHaveLength(2);
    await waitFor(() => expect(shareButton()).toBeEnabled());
    expect(getSharePhoto).toHaveBeenCalledWith("d3", "a");
    await userEvent.click(screen.getByRole("button", { name: "Photograph 2" }));
    await waitFor(() => expect(getSharePhoto).toHaveBeenCalledWith("d3", "b"));
    await waitFor(() => expect(shareButton()).toBeEnabled());
    await userEvent.click(shareButton());
    expect(sharePicture).toHaveBeenCalledWith(card);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("puts your line on the card, and cannot send the old one meanwhile", async () => {
    await open([sighting("a")]);
    await waitFor(() => expect(shareButton()).toBeEnabled());
    await userEvent.type(screen.getByRole("textbox"), "Fond of rusk");
    expect(shareButton()).toBeDisabled();
    await waitFor(() => expect(shareButton()).toBeEnabled());
    expect(vi.mocked(drawDogCard).mock.lastCall?.[1].line).toBe("Fond of rusk");
  });

  it("stays open when they back out or it fails", async () => {
    vi.mocked(sharePicture).mockResolvedValueOnce("cancelled").mockRejectedValueOnce(new Error("x"));
    await open([sighting("a")]);
    await waitFor(() => expect(shareButton()).toBeEnabled());
    await userEvent.click(shareButton());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.click(shareButton());
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});
