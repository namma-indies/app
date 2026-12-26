// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import indexHtml from "../index.html?raw";

vi.mock("@capacitor/core", () => ({
  Capacitor: { isNativePlatform: () => true, isPluginAvailable: () => false, getPlatform: () => "ios" },
}));
vi.mock("@capacitor/app", () => ({ App: { addListener: vi.fn() } }));
vi.mock("./screens/Capture", () => ({ default: () => <p>Camera</p> }));
vi.mock("./screens/Dex", () => ({ default: () => null }));
vi.mock("./screens/Admin", () => ({ default: () => null }));
vi.mock("./screens/SignIn", () => ({ default: () => <p>Sign-in gate</p> }));
vi.mock("./components/Celebration", () => ({ default: () => null }));
vi.mock("./components/AccountMenu", () => ({ default: ({ onSignOut }: { onSignOut: () => void }) =>
  <button onClick={onSignOut}>sign out</button> }));
vi.mock("./offline/queue", () => ({
  nextRetryAt: async () => null, failedCount: async () => 0, flush: async () => {}, setOnFlushed: () => {}, setOnUnauthorized: () => {},
}));
vi.mock("./api", async (original) => ({ ...await original<typeof import("./api")>(), getDex: vi.fn(),
  getMe: vi.fn(async () => ({ is_moderator: false })), getAccount: vi.fn() }));

import App from "./App";
import { getAccount, getDex, HttpError, UnauthorizedError, type DexResponse } from "./api";
import { rememberSignedIn, wasSignedIn } from "./lastSession";

/** A /dex the test answers when it chooses, like a slow network. */
function slowDex() {
  let answer!: (r: DexResponse) => void;
  let fail!: (e: unknown) => void;
  vi.mocked(getDex).mockReturnValue(new Promise((res, rej) => { answer = res; fail = rej; }));
  return { answer: () => act(async () => answer({ sightings: [] })), fail: (e: unknown) => act(async () => fail(e)) };
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it("opens on the camera without waiting for the server when signed in last time", async () => {
  rememberSignedIn(true);
  const dex = slowDex();
  render(<App />);
  expect(screen.getByText("Camera")).toBeInTheDocument();
  await dex.answer();
  expect(screen.getByText("Camera")).toBeInTheDocument();
});

it("waits for the server on a first launch, then remembers", async () => {
  const dex = slowDex();
  render(<App />);
  expect(screen.queryByText("Camera")).not.toBeInTheDocument();
  await dex.answer();
  expect(screen.getByText("Camera")).toBeInTheDocument();
  expect(wasSignedIn()).toBe(true);
});

it("falls back to the sign-in gate, and forgets, when the session has died", async () => {
  rememberSignedIn(true);
  const dex = slowDex();
  render(<App />);
  await dex.fail(new UnauthorizedError());
  expect(screen.getByText("Sign-in gate")).toBeInTheDocument();
  expect(wasSignedIn()).toBe(false);
});

it("still shows a suspension, and forgets", async () => {
  rememberSignedIn(true);
  vi.mocked(getAccount).mockResolvedValue({ status: "active", purge_after: null, can_cancel: false, has_email: true,
    grace_days: 7, suspended: true, counts: { uploads: 0, sightings: 0, voice_notes: 0 } });
  const dex = slowDex();
  render(<App />);
  await dex.fail(new HttpError(403));
  expect(await screen.findByText("Your account has been suspended")).toBeInTheDocument();
  expect(wasSignedIn()).toBe(false);
});

it("stays usable, and remembered, with no network", async () => {
  rememberSignedIn(true);
  const dex = slowDex();
  render(<App />);
  await dex.fail(new TypeError("Load failed"));
  expect(screen.getByText("Camera")).toBeInTheDocument();
  expect(wasSignedIn()).toBe(true);
});

it("does not sign someone back in when the launch check lands after they signed out", async () => {
  rememberSignedIn(true);
  const dex = slowDex();
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "sign out" }));
  await dex.answer();
  expect(screen.getByText("Sign-in gate")).toBeInTheDocument();
  expect(wasSignedIn()).toBe(false);
});

it("blocks the first paint on nothing remote", () => {
  expect(indexHtml).not.toMatch(/<link[^>]+rel="stylesheet"[^>]+https?:/s);
  expect(indexHtml).not.toMatch(/fonts\.googleapis/);
});
