// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../offline/queue", () => ({ flush: vi.fn(async () => { calls.push("live"); }) }));
vi.mock("../components/LocationPicker", () => ({
  default: ({ onPick }: { onPick: (p: unknown) => void }) => (
    <button onClick={() => onPick({ lat: 12.97, lng: 77.64, source: "pin" })}>pick Domlur</button>
  ),
}));
vi.mock("../capture/takePhoto", () => ({ isNative: () => false, choosePhotosIfNative: vi.fn() }));

/** What happened, in order: live flushes and old-photo uploads. */
let calls: string[] = [];
let uploads: { url: string; form: FormData }[] = [];
let known: string[] = [];
let me = "asha";
let online = true;
/** Answers for the next uploads; 201 once it runs out. */
let answers: { status: number; retryAfter?: number; body?: unknown }[] = [];

const EXIF = { captured_at_local: "2023-08-05T18:42:11", utc_offset_minutes: 330, lat: 12.93, lng: 77.62, has_date: true, has_location: true };
const NONE = { captured_at_local: null, utc_offset_minutes: null, lat: null, lng: null, has_date: false, has_location: false };
/** A photo's "EXIF" is its text, so each test says what the file knows. */
const full = (name: string) => JSON.stringify({ ...EXIF, name });
const noPlace = (name: string, at = "2023-08-05T18:42:11") => JSON.stringify({ ...EXIF, captured_at_local: at, lat: null, lng: null, has_location: false, name });
const nothing = (name: string) => JSON.stringify({ ...NONE, name });

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers });

async function server(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!online) throw new TypeError("Failed to fetch");
  const url = String(input);
  if (url.endsWith("/me")) return json({ id: me, display_name: null, is_moderator: false });
  if (url.endsWith("/imports/known")) {
    const { tokens } = JSON.parse(init!.body as string) as { tokens: string[] };
    return json({ known: tokens.filter((t) => known.includes(t)) });
  }
  const form = init!.body as FormData;
  if (url.endsWith("/photo/metadata")) return json(JSON.parse(await (form.get("head") as File).text()));
  const { status, retryAfter, body } = answers.shift() ?? { status: 201 };
  calls.push(`old:${status}`);
  uploads.push({ url, form });
  return json(body ?? { sighting_id: "s" }, status, retryAfter ? { "Retry-After": String(retryAfter) } : {});
}

type Modules = { store: typeof import("./store"); intake: typeof import("./intake"); uploader: typeof import("./uploader"); OldPhotos: typeof import("./OldPhotos").default };
/** As if the app was closed and opened again: same disk, fresh memory. */
async function launch(): Promise<Modules> {
  vi.resetModules();
  const [store, intake, uploader, ui] = await Promise.all([import("./store"), import("./intake"), import("./uploader"), import("./OldPhotos")]);
  return { store, intake, uploader, OldPhotos: ui.default };
}

const sources = (...texts: string[]) => texts.map((text) => async () => new File([text], "a.jpg", { type: "image/jpeg" }));

async function addAll(app: Modules, ...texts: string[]) {
  await app.intake.refreshOwner();
  const picked = await app.intake.copyPhotos(sources(...texts), () => {});
  await app.intake.readDetails();
  return picked;
}
async function queueReady(app: Modules) {
  await app.store.queuePhotos((await app.store.listOldPhotos()).filter((p) => app.store.originOf(p)).map((p) => p.id));
}

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
  calls = []; uploads = []; known = []; answers = []; me = "asha"; online = true;
  vi.stubGlobal("fetch", vi.fn(server));
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("what gets recorded", () => {
  it("keeps the file's own date and place, never here-and-now", async () => {
    const app = await launch();
    await addAll(app, full("a"));
    await queueReady(app);
    await app.uploader.sendOldPhotos();
    const { url, form } = uploads[0];
    expect(url).toContain("/sighting?source=import");
    expect(form.get("captured_at")).toBe("2023-08-05T13:12:11.000Z");
    expect([form.get("lat"), form.get("lng"), form.get("geo_source")]).toEqual(["12.93", "77.62", "exif"]);
    expect(await app.store.listOldPhotos()).toEqual([]);
    expect(await app.store.getProgress()).toEqual({ total: 1, saved: 1, already: 0 });
  });

  it("won't send a photo that is missing its date or place", async () => {
    const app = await launch();
    await addAll(app, nothing("a"), noPlace("b"));
    await queueReady(app);
    await app.uploader.sendOldPhotos();
    expect(uploads).toHaveLength(0);
    expect(await app.store.listOldPhotos()).toHaveLength(2);
  });

  it.each(["1980-01-01T00:00:00", "2999-01-01T00:00:00"])("asks rather than believing a camera clock that says %s", async (at) => {
    const app = await launch();
    await addAll(app, noPlace("a", at));
    expect(app.store.takenAt((await app.store.listOldPhotos())[0])).toBeNull();
  });

  it("lets a place set by hand win over the file's, as a pin", async () => {
    const app = await launch();
    await addAll(app, full("a"));
    const [photo] = await app.store.listOldPhotos();
    expect(app.store.originOf({ ...photo, place: { lat: 1, lng: 2 } })).toMatchObject({ lat: 1, lng: 2, geo_source: "pin" });
  });
});

describe("the same photo twice", () => {
  it("is skipped within a pick, across picks, and when the server has it", async () => {
    const app = await launch();
    expect(await addAll(app, full("a"), full("a"))).toMatchObject({ added: 1, repeats: 1 });
    expect(await addAll(app, full("a"))).toMatchObject({ added: 0, repeats: 1 });
    const [{ token, id }] = await app.store.listOldPhotos();
    await app.store.removePhotos([id]);
    known = [token];
    expect(await addAll(app, full("a"), full("b"))).toMatchObject({ added: 1, repeats: 1 });
  });

  it("carries the same name into the upload, so a lost reply can't make two", async () => {
    const app = await launch();
    await addAll(app, full("a"));
    await queueReady(app);
    vi.mocked(fetch).mockImplementationOnce(server).mockImplementationOnce(async (...args) => { await server(...args); throw new TypeError("lost reply"); });
    await app.uploader.sendOldPhotos();
    answers = [{ status: 201, body: { duplicate: true } }];
    await (await launch()).uploader.sendOldPhotos();
    expect(uploads).toHaveLength(2);
    expect(uploads[1].form.get("client_token")).toBe(uploads[0].form.get("client_token"));
    expect(await app.store.getProgress()).toEqual({ total: 1, saved: 0, already: 1 });
  });
});

describe("interrupted and offline", () => {
  it("picks up where it left off after the app is closed", async () => {
    const app = await launch();
    await addAll(app, full("a"), full("b"), full("c"));
    await queueReady(app);
    answers = [{ status: 201 }, { status: 503 }, { status: 503 }];
    await app.uploader.sendOldPhotos();
    const reopened = await launch();
    expect(await reopened.store.listOldPhotos()).toHaveLength(2);
    await reopened.uploader.sendOldPhotos();
    expect(await reopened.store.listOldPhotos()).toEqual([]);
    expect(await reopened.store.getProgress()).toEqual({ total: 3, saved: 3, already: 0 });
  });

  it("without signal, leaves photos unread instead of calling them undated", async () => {
    const app = await launch();
    await app.intake.refreshOwner();
    online = false;
    await app.intake.copyPhotos(sources(full("a")), () => {});
    await app.intake.readDetails();
    expect((await app.store.listOldPhotos())[0].md).toBeNull();
    online = true;
    await app.intake.readDetails();
    expect(app.store.originOf((await app.store.listOldPhotos())[0])).toMatchObject({ geo_source: "exif" });
  });

  it("sends live sightings before each old photo", async () => {
    const app = await launch();
    await addAll(app, full("a"), full("b"));
    await queueReady(app);
    await app.uploader.sendOldPhotos();
    expect(calls).toEqual(["live", "old:201", "live", "old:201"]);
  });

  it("waits out the server's limit, across a restart, without losing anything", async () => {
    const app = await launch();
    await addAll(app, full("a"), full("b"));
    await queueReady(app);
    answers = [{ status: 201 }, { status: 429, retryAfter: 1800 }];
    await app.uploader.sendOldPhotos();
    await (await launch()).uploader.sendOldPhotos();
    expect(uploads).toHaveLength(2);
    expect(await app.store.listOldPhotos()).toMatchObject([{ state: "queued" }]);
  });

  it("sets aside a photo the server refuses and carries on", async () => {
    const app = await launch();
    await addAll(app, full("a"), full("b"));
    await queueReady(app);
    answers = [{ status: 422 }];
    await app.uploader.sendOldPhotos();
    expect(uploads).toHaveLength(2);
    expect(await app.store.listOldPhotos()).toMatchObject([{ state: "failed" }]);
  });

  it("never sends one person's photos from another's account", async () => {
    const app = await launch();
    await addAll(app, full("a"));
    await queueReady(app);
    me = "ravi";
    await app.intake.refreshOwner();
    await app.uploader.sendOldPhotos();
    expect(uploads).toHaveLength(0);
    me = "asha";
    await app.intake.refreshOwner();
    await app.uploader.sendOldPhotos();
    expect(uploads).toHaveLength(1);
  });
});

it("turns away HEIC, videos and empty files at the door", async () => {
  const app = await launch();
  const picked = await app.intake.copyPhotos([
    async () => new File(["\0\0\0\x18ftypheic...."], "a.heic", { type: "image/heic" }),
    async () => new File(["clip"], "a.mp4", { type: "video/mp4" }),
    async () => new File([], "a.jpg", { type: "image/jpeg" }),
    async () => { throw new Error("gone"); },
  ], () => {});
  expect(picked).toMatchObject({ added: 0, unusable: 4, heic: true });
});

describe("the sheet", () => {
  async function choose(...texts: string[]) {
    const { OldPhotos } = await launch();
    render(<OldPhotos />);
    fireEvent.click(screen.getByRole("button", { name: /add many old photos/ }));
    fireEvent.change(screen.getByLabelText("choose old photos"), {
      target: { files: texts.map((text) => new File([text], "a.jpg", { type: "image/jpeg" })) },
    });
  }

  it("asks once for a group, and adds only what is ready", async () => {
    await choose(full("a"), noPlace("b"), noPlace("c"), noPlace("d", "2022-01-02T10:00:00"), nothing("e"));
    await screen.findByText("Ready (1)");
    await screen.findByText("No date (1)");
    const places = (await screen.findByText("No place (3)")).closest("section")!;
    expect(within(places).getByRole("button", { name: "Tap photos first" })).toBeDisabled();
    fireEvent.click(within(places).getByRole("button", { name: "Select 5 Aug 2023" }));
    fireEvent.click(within(places).getByRole("button", { name: "Set place for 2 photos" }));
    fireEvent.click(screen.getByText("pick Domlur"));
    await screen.findByText("Ready (3)");
    fireEvent.click(screen.getByRole("button", { name: "Add 3 photos" }));
    await waitFor(() => expect(uploads).toHaveLength(3));
    expect(uploads.map((u) => u.form.get("geo_source"))).toEqual(["exif", "pin", "pin"]);
    await screen.findByText(/3 photos added to your Journal/);
    expect(screen.getByText("No place (1)")).toBeInTheDocument();
    expect(screen.getByText("No date (1)")).toBeInTheDocument();
  });

  it("dates a group, can skip the place, and can undo both", async () => {
    await choose(nothing("a"), nothing("b"));
    const dates = (await screen.findByText("No date (2)")).closest("section")!;
    fireEvent.click(within(dates).getByRole("button", { name: "Select all 2" }));
    fireEvent.change(within(dates).getByLabelText("I know"), { target: { value: "exact" } });
    const when = within(dates).getByLabelText("When were these taken?");
    fireEvent.change(when, { target: { value: "2999-01-01T10:00" } });
    fireEvent.click(within(dates).getByRole("button", { name: "Set for 2 photos" }));
    expect(within(dates).getByRole("alert")).toHaveTextContent("future");
    fireEvent.change(when, { target: { value: "2021-06-01T10:00" } });
    fireEvent.click(within(dates).getByRole("button", { name: "Set for 2 photos" }));
    const places = (await screen.findByText("No place (2)")).closest("section")!;
    fireEvent.click(within(places).getByRole("button", { name: "Select all 2" }));
    fireEvent.click(within(places).getByRole("button", { name: "Skip the place" }));
    await screen.findByText("Ready (2)");
    fireEvent.click(screen.getByRole("button", { name: /Undo what I filled in/ }));
    await screen.findByText("No date (2)");
  });

  it("takes a rough date, shows it as rough and sends how rough it is", async () => {
    await choose(JSON.stringify({ ...EXIF, captured_at_local: null, has_date: false, name: "a" }));
    const dates = (await screen.findByText("No date (1)")).closest("section")!;
    fireEvent.click(within(dates).getByRole("button", { name: "Undated photo 1" }));
    fireEvent.change(within(dates).getByLabelText("I know"), { target: { value: "season" } });
    fireEvent.change(within(dates).getByLabelText("Season"), { target: { value: "summer" } });
    fireEvent.change(within(dates).getByLabelText("Year"), { target: { value: "2023" } });
    fireEvent.click(within(dates).getByRole("button", { name: "Set for 1 photo" }));
    await screen.findByText("summer 2023");
    fireEvent.click(screen.getByRole("button", { name: "Add 1 photo" }));
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(uploads[0].form.get("date_precision")).toBe("season");
    expect(uploads[0].form.get("captured_at")).toMatch(/^2023-04-1/);
  });
});
