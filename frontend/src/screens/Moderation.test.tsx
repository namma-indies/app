// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  getModerationQueue: vi.fn(),
  getReportedNames: async () => ({ items: [] }),
  reviewSighting: vi.fn(),
  banObserver: vi.fn(),
}));

import { banObserver, getModerationQueue, reviewSighting, type ModerationItem } from "../api";
import Moderation from "./Moderation";
import { isBusy } from "../update/reloadGuard";

afterEach(cleanup);

function item(over: Partial<ModerationItem> = {}): ModerationItem {
  return {
    sighting_id: "s1",
    captured_at: "2026-08-01T10:00:00Z",
    review_status: "pending",
    observer: "Priya",
    report_count: 1,
    reasons: ["endangers_dog"],
    notes: [],
    thumb_url: "https://example.test/a_thumb.webp",
    ...over,
  };
}

describe("Moderation", () => {
  it("says so plainly when nothing is reported", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [] });
    render(<Moderation onUnauthorized={() => {}} />);
    expect(await screen.findByText(/NOTHING REPORTED/)).toBeInTheDocument();
  });

  it("shows why it was reported, not just that it was", async () => {
    // A moderator deciding whether a photo endangers an animal needs the
    // reason: the same picture can be fine or not depending on what someone
    // recognised in it.
    vi.mocked(getModerationQueue).mockResolvedValue({
      items: [item({ notes: ["shows the gate she sleeps behind"], report_count: 3 })],
    });
    render(<Moderation onUnauthorized={() => {}} />);

    expect(await screen.findByText(/PUTS THE ANIMAL AT RISK/)).toBeInTheDocument();
    expect(screen.getByText(/shows the gate she sleeps behind/)).toBeInTheDocument();
    expect(screen.getByText(/3 REPORTS/)).toBeInTheDocument();
  });

  it.each([["cat", /PUTS THE CAT AT RISK/, /NOT A CAT/], ["dog", /PUTS THE DOG AT RISK/, /NOT A DOG/], [null, /PUTS THE ANIMAL AT RISK/, /NOT AN ANIMAL/]] as const)("names the animal in the reasons: %s", async (species, risk, not) => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [item({ species, reasons: ["endangers_dog", "not_a_dog"] })] });
    render(<Moderation onUnauthorized={() => {}} />);
    expect(await screen.findByText(risk)).toBeInTheDocument();
    expect(screen.getByText(not)).toBeInTheDocument();
  });

  it("flags a sighting reported again after a moderator cleared it", async () => {
    // Otherwise a fresh concern about already-reviewed content looks identical
    // to a first report, and the moderator re-decides without knowing they are.
    vi.mocked(getModerationQueue).mockResolvedValue({
      items: [item({ review_status: "valid" })],
    });
    render(<Moderation onUnauthorized={() => {}} />);
    expect(await screen.findByText(/REPORTED AGAIN AFTER REVIEW/)).toBeInTheDocument();
  });

  it("keeps a banned account's reports in the queue, marked, with no second ban", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({
      items: [item({ observer_id: "o1", observer_banned: true })],
    });
    render(<Moderation onUnauthorized={() => {}} />);
    expect(await screen.findByText(/BANNED ACCOUNT/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Ban / })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "HIDE IT" })).toBeInTheDocument();
  });

  it("banning marks the person's rows instead of dropping them", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({
      items: [item({ observer_id: "o1" }), item({ sighting_id: "s2", observer_id: "o1" })],
    });
    vi.mocked(banObserver).mockResolvedValue(undefined as never);
    const ask = vi.spyOn(window, "prompt").mockReturnValue("Repeated abuse");
    render(<Moderation onUnauthorized={() => {}} />);
    await userEvent.click((await screen.findAllByRole("button", { name: "Ban Priya" }))[0]);
    expect(banObserver).toHaveBeenCalledWith("o1", "Repeated abuse");
    expect(await screen.findAllByText(/BANNED ACCOUNT/)).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Ban Priya" })).not.toBeInTheDocument();
    expect(ask.mock.calls[0][0]).toMatch(/taken down/);
    ask.mockRestore();
  });

  it("hiding sends the verdict and drops the row", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [item()] });
    vi.mocked(reviewSighting).mockResolvedValue(undefined);
    render(<Moderation onUnauthorized={() => {}} />);

    await userEvent.type(await screen.findByLabelText("Decision reason"), "Evidence reviewed");
    expect(isBusy()).toBe(true);
    await userEvent.click(await screen.findByRole("button", { name: "HIDE IT" }));

    expect(reviewSighting).toHaveBeenCalledWith("s1", "rejected", "Evidence reviewed");
    await waitFor(() => expect(screen.queryByText("HIDE IT")).not.toBeInTheDocument());
    await waitFor(() => expect(isBusy()).toBe(false));
  });

  it("keeps a failed decision's reason visible and protects it until retry succeeds", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [item()] });
    vi.mocked(reviewSighting).mockRejectedValueOnce(new Error("temporary failure")).mockResolvedValue(undefined);
    render(<Moderation onUnauthorized={() => {}} />);
    await userEvent.type(await screen.findByLabelText("Decision reason"), "Keep this reason");
    await userEvent.click(screen.getByRole("button", { name: "HIDE IT" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your reason is kept");
    expect(screen.getByLabelText("Decision reason")).toHaveValue("Keep this reason");
    expect(isBusy()).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "HIDE IT" }));
    await waitFor(() => expect(screen.queryByText("HIDE IT")).not.toBeInTheDocument());
    await waitFor(() => expect(isBusy()).toBe(false));
  });

  it("requires a reason before a decision and marks an urgent overdue report", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [item({ severe: true,
      first_reported_at: "2026-01-01T00:00:00Z", response_due_at: "2026-01-01T02:00:00Z" })] });
    render(<Moderation onUnauthorized={() => {}} />);
    expect(await screen.findByRole("button", { name: "HIDE IT" })).toBeDisabled();
    expect(screen.getByText(/URGENT/)).toBeInTheDocument();
    expect(screen.getByText(/OVERDUE/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Decision reason"), "Privacy concern confirmed");
    expect(screen.getByRole("button", { name: "HIDE IT" })).toBeEnabled();
  });

  it("keeping it sends the opposite verdict", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({ items: [item()] });
    vi.mocked(reviewSighting).mockResolvedValue(undefined);
    render(<Moderation onUnauthorized={() => {}} />);

    await userEvent.type(await screen.findByLabelText("Decision reason"), "Evidence reviewed");
    await userEvent.click(await screen.findByRole("button", { name: "KEEP IT" }));

    expect(reviewSighting).toHaveBeenCalledWith("s1", "valid", "Evidence reviewed");
  });

  it("a note written by a reporter is rendered as text, never markup", async () => {
    vi.mocked(getModerationQueue).mockResolvedValue({
      items: [item({ notes: ['<img src=x onerror="alert(1)">'] })],
    });
    const { container } = render(<Moderation onUnauthorized={() => {}} />);

    await screen.findByText(/<img src=x/);
    expect(container.querySelector("img[onerror]")).toBeNull();
  });
});
