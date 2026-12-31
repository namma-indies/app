// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../offline/queue", () => ({
  enqueue: vi.fn(),
  flush: vi.fn(),
}));

vi.mock("../capture/takePhoto", () => ({
  shutterIsFilePicker: vi.fn(() => false), // a phone, unless a test says computer
  takePhotoIfNative: vi.fn(),
  chooseFromGalleryIfNative: vi.fn(),
  isNative: vi.fn(() => false), // web path unless a test enables the native picker
}));

const readPhotoMetadata = vi.fn();
vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return { ...actual, readPhotoMetadata: (f: Blob) => readPhotoMetadata(f) };
});

import { enqueue, flush } from "../offline/queue";
import Capture from "./Capture";
import { chooseFromGalleryIfNative, isNative, shutterIsFilePicker } from "../capture/takePhoto";
import { UnauthorizedError, type PhotoMetadata } from "../api";
import { createUpdateController } from "../update/appUpdate";
import { isBusy, onBusyChange } from "../update/reloadGuard";

const stopUpdates: (() => void)[] = [];
afterEach(() => {
  stopUpdates.splice(0).forEach((stop) => stop());
  cleanup();
});

function updates() {
  const reload = vi.fn();
  const setPrompt = vi.fn();
  const controller = createUpdateController({
    isBusy, onBusyChange, reload, setPrompt, isHidden: () => true, defer: (cb) => cb(),
  });
  stopUpdates.push(controller.dispose);
  return { controller, reload, setPrompt };
}

const FULL_EXIF = {
  captured_at_local: "2026-08-05T18:42:11",
  utc_offset_minutes: 330,
  lat: 12.9352,
  lng: 77.6245,
  has_date: true,
  has_location: true,
};

const NOTHING = {
  captured_at_local: null,
  utc_offset_minutes: null,
  lat: null,
  lng: null,
  has_date: false,
  has_location: false,
};

function oldPhoto(name = "old.jpg"): File {
  return new File(["x"], name, { type: "image/jpeg" });
}

beforeEach(() => {
  vi.mocked(enqueue).mockReset().mockResolvedValue(undefined);
  vi.mocked(flush).mockReset().mockResolvedValue(undefined);
  readPhotoMetadata.mockReset();
  vi.mocked(isNative).mockReset().mockReturnValue(false);
  vi.mocked(shutterIsFilePicker).mockReset().mockReturnValue(false);
  vi.mocked(chooseFromGalleryIfNative).mockReset();
  Object.defineProperty(URL, "createObjectURL", {
    value: (b: Blob) => `blob:${(b as File).name}`,
    writable: true,
  });
  Object.defineProperty(URL, "revokeObjectURL", { value: () => {}, writable: true });
  // No geolocation unless a test provides it -- imports must never silently
  // fall back to the current position.
  Object.defineProperty(navigator, "geolocation", {
    value: undefined,
    writable: true,
    configurable: true,
  });
  // Belt and braces: `value: undefined` leaves the key in place, so anything
  // testing `"geolocation" in navigator` would still see it.
});

async function importFile(file = oldPhoto()) {
  const input = screen.getByLabelText("choose from photos") as HTMLInputElement;
  await userEvent.upload(input, file);
}

describe("updates during photo metadata preflight (#175)", () => {
  it.each(["staged photo", "origin prompt"])("holds through the handoff to the %s", async (destination) => {
    let finish!: (md: PhotoMetadata) => void;
    readPhotoMetadata.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    const u = updates();
    render(<Capture />);
    await importFile();
    u.controller.updateReady();
    expect(u.setPrompt).toHaveBeenCalledWith(true);
    expect(u.reload).not.toHaveBeenCalled();

    await act(async () => finish(destination === "staged photo" ? FULL_EXIF : NOTHING));
    expect(isBusy()).toBe(true);
    expect(u.reload).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText(destination === "staged photo" ? "CLEAR ALL" : "Cancel"));
    expect(isBusy()).toBe(false);
    expect(u.reload).toHaveBeenCalledTimes(1);
  });

  it("releases the hold when a failed session abandons the import", async () => {
    let fail!: (error: Error) => void;
    readPhotoMetadata.mockReturnValue(new Promise((_resolve, reject) => { fail = reject; }));
    const u = updates();
    render(<Capture />);
    await importFile();
    u.controller.updateReady();
    expect(u.reload).not.toHaveBeenCalled();
    await act(async () => fail(new UnauthorizedError()));
    expect(screen.getByText("Session expired. Sign in again.")).toBeInTheDocument();
    expect(isBusy()).toBe(false);
    expect(u.reload).toHaveBeenCalledTimes(1);
  });

  it("does not let an older preflight release a newer selection's hold", async () => {
    let finishOld!: (md: PhotoMetadata) => void;
    let finishNew!: (md: PhotoMetadata) => void;
    readPhotoMetadata
      .mockReturnValueOnce(new Promise((resolve) => { finishOld = resolve; }))
      .mockReturnValueOnce(new Promise((resolve) => { finishNew = resolve; }));
    const u = updates();
    render(<Capture />);
    await importFile(oldPhoto("first.jpg"));
    await importFile(oldPhoto("second.jpg"));
    u.controller.updateReady();
    await act(async () => finishOld(FULL_EXIF));
    expect(isBusy()).toBe(true);
    expect(u.reload).not.toHaveBeenCalled();
    await act(async () => finishNew(NOTHING));
    expect(u.reload).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText("Cancel"));
    expect(u.reload).toHaveBeenCalledTimes(1);
  });
});

describe("gallery clips", () => {
  function clip(name = "old.mp4", type = "video/mp4") {
    return new File(["old clip bytes"], name, { type, lastModified: new Date("2020-01-01").getTime() });
  }

  async function confirmTime() {
    fireEvent.change(screen.getByLabelText(/roughly when/), { target: { value: "2026-07-14T09:30" } });
    await userEvent.click(screen.getByText("Add without a place"));
  }

  it.each([["old.mp4", "video/mp4"], ["old.mov", "video/quicktime"], ["old.webm", "video/webm"], ["old.MOV", ""]])("accepts %s with an explicit time, never filesystem time or current GPS", async (name, type) => {
    const getCurrentPosition = vi.fn();
    Object.defineProperty(navigator, "geolocation", { value: { getCurrentPosition }, configurable: true });
    const file = clip(name, type);
    const { container } = render(<Capture />);
    await importFile(file);
    expect(screen.getByText("ABOUT THIS CLIP")).toBeInTheDocument();
    expect(screen.getByLabelText(/roughly when/)).toHaveValue("");
    await userEvent.click(screen.getByText("Add without a place"));
    expect(screen.getByRole("alert")).toHaveTextContent("rough date and time");
    expect(enqueue).not.toHaveBeenCalled();
    await confirmTime();
    expect(container.querySelector("video")).toHaveAttribute("src", `blob:${name}`);
    await userEvent.click(screen.getByText("LOG IT"));
    expect(enqueue).toHaveBeenCalledWith(expect.objectContaining({ video: file, photos: undefined, captured_at: new Date("2026-07-14T09:30").toISOString(), geo_source: "none", lat: undefined, lng: undefined }));
    expect(readPhotoMetadata).not.toHaveBeenCalled();
    expect(getCurrentPosition).not.toHaveBeenCalled();
  });

  it("routes a native gallery clip through the same origin prompt", async () => {
    vi.mocked(isNative).mockReturnValue(true);
    vi.mocked(chooseFromGalleryIfNative).mockResolvedValue(clip());
    render(<Capture />);
    await userEvent.click(screen.getByText("or add a photo or clip from your gallery"));
    expect(await screen.findByText("ABOUT THIS CLIP")).toBeInTheDocument();
    expect(readPhotoMetadata).not.toHaveBeenCalled();
  });

  it("native cancellation does not reopen the web file chooser or stage anything", async () => {
    vi.mocked(isNative).mockReturnValue(true);
    vi.mocked(chooseFromGalleryIfNative).mockResolvedValue(null);
    render(<Capture />);
    const open = vi.spyOn(screen.getByLabelText("choose from photos"), "click");
    await userEvent.click(screen.getByText("or add a photo or clip from your gallery"));
    expect(open).not.toHaveBeenCalled();
    expect(screen.queryByText("ABOUT THIS CLIP")).not.toBeInTheDocument();
    expect(enqueue).not.toHaveBeenCalled();
  });

  it("queues a gallery clip with manually entered historical coordinates offline", async () => {
    vi.mocked(flush).mockRejectedValue(new TypeError("offline"));
    const file = clip();
    render(<Capture />);
    await importFile(file);
    fireEvent.change(screen.getByLabelText(/roughly when/), { target: { value: "2026-07-14T09:30" } });
    await userEvent.click(screen.getByText("set where it was taken"));
    await userEvent.click(screen.getByText("ENTER COORDINATES"));
    await userEvent.type(screen.getByLabelText("latitude"), "10.2381");
    await userEvent.type(screen.getByLabelText("longitude"), "77.4892");
    await userEvent.click(screen.getByText("USE THESE"));
    await userEvent.click(screen.getByText("Add sighting"));
    await userEvent.click(screen.getByText("LOG IT"));
    expect(enqueue).toHaveBeenCalledWith(expect.objectContaining({ video: file, lat: 10.2381, lng: 77.4892, geo_source: "pin", captured_at: new Date("2026-07-14T09:30").toISOString() }));
    expect(screen.getByText("Saved on this device · waiting to upload")).toBeInTheDocument();
  });

  it("cancels and reselects the same clip with empty time and place", async () => {
    const file = clip();
    const { container } = render(<Capture />);
    await importFile(file);
    fireEvent.change(screen.getByLabelText(/roughly when/), { target: { value: "2026-07-14T09:30" } });
    await userEvent.click(screen.getByText("Cancel"));
    expect(container.querySelector("video")).toBeNull();
    await importFile(file);
    expect(screen.getByLabelText(/roughly when/)).toHaveValue("");
    expect(enqueue).not.toHaveBeenCalled();
  });

  it("removing an imported clip clears its metadata before a live capture", async () => {
    // The live capture that follows the removed clip has no EXIF and no fix,
    // so it is a placeless save that needs the explicit confirm (#82).
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await importFile(clip());
    await confirmTime();
    await userEvent.click(screen.getByText("Remove clip"));
    await userEvent.upload(screen.getByLabelText("capture photo"), oldPhoto("live.jpg"));
    await userEvent.click(screen.getByText("LOG IT"));
    expect(enqueue).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText("LOG WITHOUT A PLACE"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const sent = vi.mocked(enqueue).mock.calls[0][0];
    expect(sent.video).toBeUndefined();
    expect(Date.now() - new Date(sent.captured_at).getTime()).toBeLessThan(60_000);
    expect(sent.geo_source).toBe("none");
  });

  it("rejects a future capture time", async () => {
    render(<Capture />);
    await importFile(clip());
    fireEvent.change(screen.getByLabelText(/roughly when/), { target: { value: "2099-01-01T09:30" } });
    await userEvent.click(screen.getByText("Add without a place"));
    expect(screen.getByRole("alert")).toHaveTextContent("isn't in the future");
    expect(enqueue).not.toHaveBeenCalled();
  });

  it.each(["empty", "oversize", "unsupported"])("rejects %s video before asking or queueing", async (kind) => {
    const file = kind === "empty" ? new File([], "empty.mp4", { type: "video/mp4" }) : clip("clip.mp4", kind === "unsupported" ? "video/avi" : "video/mp4");
    if (kind === "oversize") Object.defineProperty(file, "size", { value: 100 * 1024 * 1024 + 1 });
    render(<Capture />);
    fireEvent.change(screen.getByLabelText("choose from photos"), { target: { files: [file] } });
    expect(screen.getByText(kind === "empty" ? /clip is empty/ : kind === "oversize" ? /Trim or compress/ : /Export your video/)).toBeInTheDocument();
    expect(screen.queryByText("ABOUT THIS CLIP")).not.toBeInTheDocument();
    expect(enqueue).not.toHaveBeenCalled();
  });

  it("ignores a late photo preflight after selecting a clip", async () => {
    let finish!: (md: typeof FULL_EXIF) => void;
    readPhotoMetadata.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    render(<Capture />);
    await importFile(oldPhoto());
    await importFile(clip());
    await act(async () => finish(FULL_EXIF));
    expect(screen.getByText("ABOUT THIS CLIP")).toBeInTheDocument();
    expect(screen.queryByText(/^from your photos/)).not.toBeInTheDocument();
  });
});

describe("camera-roll import: the photo's own date and place", () => {
  it("logs an EXIF-complete photo as then-and-there, without asking anything", async () => {
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);

    await importFile();
    await waitFor(() => expect(screen.getByText(/^from your photos ·/)).toBeInTheDocument());
    // No prompt: the file answered both questions.
    expect(screen.queryByText("ABOUT THIS PHOTO")).not.toBeInTheDocument();

    await userEvent.click(screen.getByText("LOG IT"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    // 18:42:11 +05:30 == 13:12:11Z. Not "now".
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
    expect(input.lat).toBeCloseTo(12.9352, 5);
    expect(input.lng).toBeCloseTo(77.6245, 5);
    expect(input.geo_source).toBe("exif");
  });

  it("never records an import as here-and-now", async () => {
    // The failure this whole feature exists to prevent: captured_at and geog
    // are the two inputs to resolve_sighting's 1km candidate search, so an
    // import stamped with the current time and place inserts a phantom into
    // the spatial prior for wherever the phone is standing.
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);

    await importFile();
    await waitFor(() => expect(screen.getByText(/^from your photos ·/)).toBeInTheDocument());
    await userEvent.click(screen.getByText("LOG IT"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const { captured_at } = vi.mocked(enqueue).mock.calls[0][0];
    const secondsAgo = (Date.now() - +new Date(captured_at)) / 1000;
    expect(secondsAgo).toBeGreaterThan(60);
  });

  it("asks when the file carries nothing", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);

    await importFile();

    await waitFor(() =>
      expect(screen.getByText("ABOUT THIS PHOTO")).toBeInTheDocument(),
    );
    expect(screen.getByLabelText(/roughly when/)).toBeInTheDocument();
  });

  it("asks only for the missing half when the date survived but GPS didn't", async () => {
    readPhotoMetadata.mockResolvedValue({ ...NOTHING, ...{ captured_at_local: "2026-08-05T18:42:11", has_date: true } });
    render(<Capture />);

    await importFile();

    await waitFor(() =>
      expect(screen.getByText("ABOUT THIS PHOTO")).toBeInTheDocument(),
    );
    // Prefilled from the file rather than blank.
    expect((screen.getByLabelText(/roughly when/) as HTMLInputElement).value).toBe(
      "2026-08-05T18:42",
    );
    expect(screen.getByText("set where it was taken")).toBeInTheDocument();
  });

  it("uses the time the person typed, in their own zone", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText("ABOUT THIS PHOTO"));

    const whenInput = screen.getByLabelText(/roughly when/) as HTMLInputElement;
    await userEvent.clear(whenInput);
    await userEvent.type(whenInput, "2026-07-14T09:30");
    await userEvent.click(screen.getByText("Add without a place"));

    await waitFor(() => expect(screen.getByText(/^from your photos ·/)).toBeInTheDocument());
    await userEvent.click(screen.getByText("LOG IT"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    // A typed value has no stated offset, so it means local time.
    expect(input.captured_at).toBe(new Date(2026, 6, 14, 9, 30, 0).toISOString());
  });

  it("saves with no coordinate when the place is skipped, rather than refusing the photo", async () => {
    // A sighting with no coordinate still counts -- it just draws no pin,
    // exactly like an offline capture. Refusing it would throw away a real
    // photo of a real dog over a field nobody remembers.
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText("ABOUT THIS PHOTO"));

    const whenInput = screen.getByLabelText(/roughly when/) as HTMLInputElement;
    await userEvent.clear(whenInput);
    await userEvent.type(whenInput, "2026-07-14T09:30");
    await userEvent.click(screen.getByText("Add without a place"));
    await waitFor(() => screen.getByText(/^from your photos ·/));
    await userEvent.click(screen.getByText("LOG IT"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.geo_source).toBe("none");
    expect(input.lat).toBeUndefined();
    expect(input.lng).toBeUndefined();
  });

  it("marks a person-supplied location as a pin, not as exif", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    Object.defineProperty(navigator, "geolocation", {
      value: {
        getCurrentPosition: (ok: PositionCallback) =>
          ok({ coords: { latitude: 12.9, longitude: 77.6, accuracy: 12 } } as GeolocationPosition),
      },
      writable: true,
      configurable: true,
    });
    render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText("ABOUT THIS PHOTO"));

    const whenInput = screen.getByLabelText(/roughly when/) as HTMLInputElement;
    await userEvent.clear(whenInput);
    await userEvent.type(whenInput, "2026-07-14T09:30");
    await userEvent.click(screen.getByText("set where it was taken"));
    await userEvent.click(screen.getByText("USE MY LOCATION"));
    await waitFor(() => expect(screen.getByText(/12\.9000, 77\.6000/)).toBeInTheDocument());
    await userEvent.click(screen.getByText("Add sighting"));
    await waitFor(() => screen.getByText(/^from your photos ·/));
    await userEvent.click(screen.getByText("LOG IT"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.geo_source).toBe("pin");
    expect(input.lat).toBeCloseTo(12.9, 4);
  });

  it("refuses to save with no date at all", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText("ABOUT THIS PHOTO"));

    await userEvent.click(screen.getByText("Add without a place"));

    expect(screen.getByText(/rough date and time/)).toBeInTheDocument();
    expect(enqueue).not.toHaveBeenCalled();
  });

  it("still asks when the preflight fails offline, instead of stranding the import", async () => {
    // readPhotoMetadata resolves to NO_METADATA on a network failure by design,
    // so an offline import lands in the prompt like any stripped photo.
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);

    await importFile();

    await waitFor(() =>
      expect(screen.getByText("ABOUT THIS PHOTO")).toBeInTheDocument(),
    );
  });

  it("cancelling the prompt stages nothing", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    const { container } = render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText("ABOUT THIS PHOTO"));

    await userEvent.click(screen.getByText("Cancel"));

    expect(screen.queryByText("ABOUT THIS PHOTO")).not.toBeInTheDocument();
    expect(container.querySelectorAll(".filmstrip-thumb")).toHaveLength(0);
    expect(screen.queryByText(/^from your photos ·/)).not.toBeInTheDocument();
  });

  it("does not offer to add more photos beside an import", async () => {
    // One import is one sighting: a live camera photo added next to it would be
    // from a different time and street, under one date and place.
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    const { container } = render(<Capture />);

    await importFile();
    await waitFor(() => screen.getByText(/^from your photos ·/));

    expect(container.querySelector(".filmstrip-add")).not.toBeInTheDocument();
  });

  it("only sends the head of the file to the preflight", async () => {
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);

    await importFile(oldPhoto("big.jpg"));

    await waitFor(() => expect(readPhotoMetadata).toHaveBeenCalled());
    // The slicing itself lives in readPhotoMetadata (covered in
    // photoMetadata.test.ts); this asserts the component hands it the file
    // rather than reading bytes itself.
    expect(readPhotoMetadata.mock.calls[0][0]).toBeInstanceOf(File);
  });

  it("clearing everything drops the imported date and place", async () => {
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);
    await importFile();
    await waitFor(() => screen.getByText(/^from your photos ·/));

    await userEvent.click(screen.getByText("CLEAR ALL"));

    // Back to the empty state, so a subsequent live capture is not logged with
    // the import's timestamp.
    expect(screen.queryByText(/^from your photos ·/)).not.toBeInTheDocument();
    expect(screen.getByText("SPOT AN INDIE")).toBeInTheDocument();
  });

  it("a live camera capture with no EXIF is still here and now", async () => {
    // The shutter path now reads the photo's own EXIF too (#82), but this file
    // carries nothing and no fix is available, so the capture is a placeless
    // save that needs the explicit confirm — and it still lands here-and-now.
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    const input = screen.getByLabelText("capture photo") as HTMLInputElement;
    await userEvent.upload(input, oldPhoto("live.jpg"));
    await userEvent.click(screen.getByText("LOG IT"));
    expect(enqueue).not.toHaveBeenCalled(); // no place → confirm first
    await userEvent.click(screen.getByText("LOG WITHOUT A PLACE"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const sent = vi.mocked(enqueue).mock.calls[0][0];
    expect(sent.geo_source).toBe("none"); // no geolocation stubbed in this test
    expect(Date.now() - +new Date(sent.captured_at)).toBeLessThan(60_000);
    expect(readPhotoMetadata).toHaveBeenCalled();
  });
});

describe("shutter capture: the photo's own EXIF (#82)", () => {
  function uploadShutterPhoto(name = "live.jpg") {
    const input = screen.getByLabelText("capture photo") as HTMLInputElement;
    return userEvent.upload(input, new File(["x"], name, { type: "image/jpeg" }));
  }

  it("uses the shutter photo's own GPS and date, not a live fix", async () => {
    // No geolocation stubbed at all: the only place that can come from is the
    // file itself. This is the exact loss #82 reports — a phone photo carrying
    // its own GPS saving placeless.
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);

    await uploadShutterPhoto();

    // The file answered, so no placeless confirm is offered.
    expect(screen.queryByText("LOG WITHOUT A PLACE")).not.toBeInTheDocument();

    await userEvent.click(screen.getByText("LOG IT"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];

    expect(input.geo_source).toBe("exif");
    expect(input.lat).toBeCloseTo(12.9352, 5);
    expect(input.lng).toBeCloseTo(77.6245, 5);
    // 18:42:11 +05:30 == 13:12:11Z. The camera's own stamp, not "now".
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
  });

  it("the file's GPS wins when a live fix also arrives", async () => {
    // #22's argument, confirmed for the shutter: a live capture is "now", and
    // the camera's own stamp is the most accurate record of where "now" was.
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    Object.defineProperty(navigator, "geolocation", {
      value: {
        getCurrentPosition: (ok: PositionCallback) =>
          ok({ coords: { latitude: 9.9, longitude: 79.9, accuracy: 5 } } as GeolocationPosition),
      },
      configurable: true,
    });
    render(<Capture />);
    await uploadShutterPhoto();

    await userEvent.click(screen.getByText("LOG IT"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.geo_source).toBe("exif");
    expect(input.lat).toBeCloseTo(12.9352, 5);
  });

  it("offers a placeless confirm when the file has no GPS and no fix is available", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await uploadShutterPhoto();

    // No fix (geolocation is undefined in beforeEach) and no file GPS, so the
    // first LOG IT press must not save — it surfaces the confirm instead.
    await userEvent.click(screen.getByText("LOG IT"));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("LOG WITHOUT A PLACE")).toBeInTheDocument();
    expect(enqueue).not.toHaveBeenCalled();
  });

  it("saves placeless only after the person confirms", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await uploadShutterPhoto();

    await userEvent.click(screen.getByText("LOG IT"));
    expect(enqueue).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText("LOG WITHOUT A PLACE"));

    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.geo_source).toBe("none");
    expect(input.lat).toBeUndefined();
    expect(input.lng).toBeUndefined();
  });

  it("shows concrete iOS location instructions on the placeless confirm", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    vi.stubGlobal("navigator", { ...navigator, userAgent: "iPhone; CPU iPhone OS 18_0" });
    render(<Capture />);
    await uploadShutterPhoto();
    await userEvent.click(screen.getByText("LOG IT"));

    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText(/Precise Location on/)).toBeInTheDocument();
  });
});

describe("the shutter on a computer is a file picker (#22)", () => {
  const DATE_ONLY = { ...FULL_EXIF, lat: null, lng: null, has_location: false };
  const pick = (name: string) =>
    userEvent.upload(screen.getByLabelText("capture photo") as HTMLInputElement, oldPhoto(name));
  const logged = async () => {
    await userEvent.click(screen.getByText("LOG IT"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    return vi.mocked(enqueue).mock.calls[0][0];
  };

  beforeEach(() => {
    vi.mocked(shutterIsFilePicker).mockReturnValue(true);
    // The laptop knows where it is, which is not where the photo was taken.
    Object.defineProperty(navigator, "geolocation", {
      value: { getCurrentPosition: (ok: PositionCallback) =>
        ok({ coords: { latitude: 9.9, longitude: 79.9, accuracy: 5 } } as GeolocationPosition) },
      configurable: true,
    });
  });

  it("asks where a dated photo with no place was taken, and keeps its date", async () => {
    readPhotoMetadata.mockResolvedValue(DATE_ONLY);
    render(<Capture />);
    await pick("old.jpg");
    await userEvent.click(await screen.findByText("Add without a place"));
    const input = await logged();
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
    expect(input.lat).toBeUndefined();
    expect(input.geo_source).toBe("none");
  });

  it("asks when a photo that says nothing was taken, instead of using now", async () => {
    readPhotoMetadata.mockResolvedValue(NOTHING);
    render(<Capture />);
    await pick("stripped.jpg");
    expect(await screen.findByLabelText(/roughly when/)).toHaveValue("");
    await userEvent.click(screen.getByText("Add without a place"));
    expect(screen.getByRole("alert")).toHaveTextContent("rough date and time");
    expect(screen.queryByText("LOG IT")).not.toBeInTheDocument();
  });

  it("takes more photos of the same moment without changing its date or place", async () => {
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);
    await pick("one.jpg");
    expect(await screen.findByLabelText("Add another photo")).toBeInTheDocument();
    readPhotoMetadata.mockResolvedValue(NOTHING);
    await pick("two.jpg");
    const input = await logged();
    expect(input.photos).toHaveLength(2);
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
    expect(input.lat).toBeCloseTo(12.9352, 5);
    expect(input.geo_source).toBe("exif");
  });
});

describe("shutter photos on a phone keep what the first one knew", () => {
  const shoot = (name: string) =>
    userEvent.upload(screen.getByLabelText("capture photo") as HTMLInputElement, oldPhoto(name));

  it("a second photo with no metadata does not erase the first one's place and date", async () => {
    readPhotoMetadata.mockResolvedValueOnce(FULL_EXIF).mockResolvedValueOnce(NOTHING);
    render(<Capture />);
    await shoot("one.jpg");
    await shoot("two.jpg");
    await userEvent.click(screen.getByText("LOG IT"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.photos).toHaveLength(2);
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
    expect(input.geo_source).toBe("exif");
  });

  it("a place set by hand beats the file's, whichever photo comes next", async () => {
    readPhotoMetadata.mockResolvedValue(FULL_EXIF);
    render(<Capture />);
    await shoot("one.jpg");
    await userEvent.click(screen.getByRole("button", { name: /change/ }));
    await userEvent.click(screen.getByText("ENTER COORDINATES"));
    const [lat, lng] = screen.getAllByRole("textbox").filter((el) => el.closest(".location-picker"));
    await userEvent.clear(lat);
    await userEvent.type(lat, "10.2381");
    await userEvent.clear(lng);
    await userEvent.type(lng, "77.4892");
    await userEvent.click(screen.getByText(/USE THESE|USE THIS|SAVE/));
    await shoot("two.jpg");
    await userEvent.click(screen.getByText("LOG IT"));
    await waitFor(() => expect(enqueue).toHaveBeenCalled());
    const input = vi.mocked(enqueue).mock.calls[0][0];
    expect(input.lat).toBeCloseTo(10.2381, 5);
    expect(input.geo_source).toBe("pin");
    expect(input.captured_at).toBe("2026-08-05T13:12:11.000Z");
  });
});
