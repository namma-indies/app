// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { colocatedGroups, esc, overlapPopupHtml, fitOnOpenAndGrowth, popupHtml, popupShift } from "./DogMap";
import type { MappableSighting } from "../api";

describe("co-located observations", () => {
  const sightings: MappableSighting[] = ["one", "two"].map((id) => ({ id, lat: 12.97, lng: 77.59, captured_at: "2026-09-15T12:00:00Z", attrs: { note: `<${id}>` }, photos: [{ thumb_url: `${id}.webp` }], observer: id, mine: false, precision: "area", cell_m: 1000 }));
  it("groups exact coordinate overlaps without altering coordinates", () => {
    const original = JSON.stringify(sightings);
    const groups = colocatedGroups([...sightings, { ...sightings[0], id: "nearby", lat: 12.97001 }]);
    expect([...groups.values()].map((g) => g.length)).toEqual([2, 1]);
    expect(JSON.stringify(sightings)).toBe(original);
  });
  it("makes every sibling individually expandable, preserving privacy and report targets", () => {
    const html = overlapPopupHtml(sightings);
    expect(html.match(/<details>/g)).toHaveLength(2);
    expect(html).toContain('data-report="one"');
    expect(html).toContain('data-report="two"');
    expect(html.match(/somewhere in this ~1 km area/g)).toHaveLength(2);
    expect(html).toContain("&lt;one&gt;");
    expect(html).not.toContain("<one>");
  });
  it("gives the day alone for someone else's sighting, and the time for yours", () => {
    const year = new Date().getFullYear();
    const html = overlapPopupHtml([
      { ...sightings[0], captured_at: `${year}-11-12T00:00:00+05:30`, day: `${year}-11-12` },
      { ...sightings[1], captured_at: new Date(year, 10, 12, 7, 40).toISOString(), day: null, mine: true },
    ]);
    const times = [...html.matchAll(/<div class="time">([^<]*)</g)].map((m) => m[1]);
    expect(times).toEqual(["12 Nov", "12 Nov · 7:40 am"]);
    expect(html).toContain("Sighting 1 · 12 Nov</summary>");
    const rough = overlapPopupHtml([{ ...sightings[0], day: "2023-04-15", date_precision: "season" }]);
    expect(rough).toContain('<div class="time">summer 2023</div>');
  });
});

// The popup is built as an HTML string and handed to setHTML(), so every
// interpolated value is an injection site. The note is typed by whoever
// logged the sighting; the photo URL and tags are server-supplied but still
// land inside attributes. The previous version escaped only "<" in the note,
// which stops a tag but not an attribute break-out.
describe("processing placeholders", () => {
  it.each([
    ["queued", "Uploaded · waiting to process"],
    ["processing", "Uploaded · processing media"],
    ["failed", "Processing failed · upload saved"],
    ["no_animal", "No animal detected · matching unavailable"],
  ])("shows %s without inventing an image or exact location", (state, label) => {
    const html = popupHtml({ thumb: "", time: "1 Aug", tags: "", processing_state: state, precision: "area", approx_km: "1" });
    expect(html).toContain(label);
    expect(html).not.toContain("<img");
    expect(html).toContain("somewhere in this ~1 km area");
  });
  it.each([["cat", "cat sighting"], ["dog", "dog sighting"], ["", "animal sighting"]])("describes the photo by species: %s", (species, alt) => {
    expect(popupHtml({ thumb: "https://example.test/p.webp", time: "1 Aug", species })).toContain(`alt="${alt}"`);
  });
  it("retains an existing image alongside processing failure", () => {
    const html = popupHtml({ thumb: "https://example.test/photo.webp", time: "1 Aug", processing_state: "failed" });
    expect(html).toContain('<img src="https://example.test/photo.webp"');
    expect(html).toContain("Processing failed");
  });
});

describe("popup escaping", () => {
  it("escapes the characters that break out of text and attributes", () => {
    expect(esc(`<b>&"'`)).toBe("&lt;b&gt;&amp;&quot;&#39;");
  });

  it("renders a note containing markup as visible text, not markup", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: '<img src=x onerror=alert(1)> a "quoted" note',
      tags: "",
    });
    expect(html).not.toContain("<img src=x");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
    expect(html).toContain("&quot;quoted&quot;");
  });

  it("does not let a photo URL escape its attribute", () => {
    const html = popupHtml({
      thumb: '" onerror="alert(1)',
      time: "1 Aug",
      note: "",
      tags: "",
    });
    expect(html).not.toContain('onerror="alert(1)');
    expect(html).toContain("&quot; onerror=&quot;alert(1)");
  });

  it("omits the note and tag blocks entirely when there is nothing to show", () => {
    const html = popupHtml({ thumb: "", time: "1 Aug", note: "", tags: "" });
    expect(html).not.toContain("popup-note");
    expect(html).not.toContain("popup-tags");
  });
});

// Attribution: Akash's call is that who logged a sighting appears on tapping
// it, never on the pin. So the name lives in the popup only.
describe("popup attribution", () => {
  it("names who logged someone else's sighting", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      observer: "Aswin",
    });
    expect(html).toContain("logged by Aswin");
  });

  it("says nothing about the observer on your own sightings", () => {
    const html = popupHtml({ thumb: "", time: "1 Aug", note: "", tags: "", observer: "" });
    expect(html).not.toContain("popup-by");
  });

  it("escapes a display name — it is user-supplied at /join", () => {
    // Observers type their own name into the passcode form, so this string is
    // no more trustworthy than the note.
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      observer: '<img src=x onerror=alert(1)>',
    });
    expect(html).not.toContain("<img src=x");
    expect(html).toContain("&lt;img src=x");
  });
})

// --- coarsened sightings ----------------------------------------------------
// Another observer's sighting comes back snapped to the centre of a grid cell.
// The popup has to say so: someone reading this map is deciding whether they
// can go and find this dog, and for a sighting that is not theirs the honest
// answer is "not from here".
describe("precision", () => {
  it("says the position is approximate when the server coarsened it", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      precision: "area",
      approx_km: "1",
    });
    expect(html).toContain("popup-approx");
    expect(html).toContain("somewhere in this ~1 km area");
  });

  it("claims nothing extra about your own sightings", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      precision: "exact",
      approx_km: "",
    });
    expect(html).not.toContain("popup-approx");
  });

  it("reports the radius the server actually used, not a hardcoded one", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      precision: "area",
      approx_km: "2.5",
    });
    expect(html).toContain("~2.5 km");
  });

  it("still escapes the radius, which reaches the DOM as text", () => {
    const html = popupHtml({
      thumb: "",
      time: "1 Aug",
      note: "",
      tags: "",
      precision: "area",
      approx_km: "<img src=x>",
    });
    expect(html).not.toContain("<img src=x>");
  });
});

// --- reporting --------------------------------------------------------------
// The report affordance lives in the popup because that is where a sighting
// that is not yours is actually looked at. It carries the id it would report,
// and one delegated listener on the map container reads it back -- popups are
// created and destroyed as markers scroll in and out of view, so per-popup
// listeners would leak with them.
describe("report button", () => {
  const base = { thumb: "", time: "1 Aug", note: "", tags: "" };

  it("offers reporting on someone else's sighting", () => {
    const html = popupHtml({ ...base, observer: "Priya", id: "abc-123" });
    expect(html).toContain('data-report="abc-123"');
  });

  it("does not offer it on your own", () => {
    const html = popupHtml({ ...base, observer: "", id: "abc-123" });
    expect(html).not.toContain("popup-report");
  });

  it("omits it when there is no id to report", () => {
    const html = popupHtml({ ...base, observer: "Priya" });
    expect(html).not.toContain("popup-report");
  });

  it("does not let a sighting id break out of the attribute", () => {
    const html = popupHtml({ ...base, observer: "Priya", id: '" onclick="alert(1)' });
    expect(html).not.toContain('onclick="alert(1)"');
    expect(html).toContain("&quot; onclick=&quot;alert(1)");
  });
});

describe("keeping an opened popup inside the map frame", () => {
  const frame = { left: 0, top: 0, right: 400, bottom: 400 };
  const m = { top: 8, right: 8, bottom: 36, left: 8 };
  const box = (left: number, top: number, w: number, h: number) => ({ left, top, right: left + w, bottom: top + h });

  it("leaves a popup that already fits alone", () => {
    expect(popupShift(box(100, 100, 200, 200), frame, m)).toEqual([0, 0]);
  });

  it("moves a popup cut off at the bottom up by the overflow, clearing the attribution", () => {
    // bottom at 450 vs an allowed 364 -> 86 up
    expect(popupShift(box(100, 250, 200, 200), frame, m)).toEqual([0, -86]);
  });

  it("moves a popup cut off at the top down", () => {
    expect(popupShift(box(100, -30, 200, 200), frame, m)).toEqual([0, 38]);
  });

  it("handles the left and right edges", () => {
    expect(popupShift(box(-20, 100, 200, 100), frame, m)).toEqual([28, 0]);
    expect(popupShift(box(300, 100, 200, 100), frame, m)).toEqual([-108, 0]);
  });

  it("shifts both axes at a corner", () => {
    expect(popupShift(box(320, 300, 150, 150), frame, m)).toEqual([-78, -86]);
  });

  it("aligns a popup taller than the frame to its top so the start stays visible", () => {
    expect(popupShift(box(100, 120, 200, 500), frame, m)).toEqual([0, -112]);
  });
});

describe("re-fitting a popup when it grows", () => {
  afterEach(() => vi.unstubAllGlobals());

  function setup() {
    const el = document.createElement("div");
    el.innerHTML = '<details><summary>Sighting 1</summary><p>more</p></details>';
    let opened: () => void = () => {};
    const popup = { on: (_e: "open", cb: () => void) => { opened = cb; }, getElement: () => el };
    const fit = vi.fn();
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { cb(0); return 0; });
    fitOnOpenAndGrowth(popup, fit);
    return { el, fit, open: () => opened() };
  }

  it("fits when it opens", () => {
    const { fit, open } = setup();
    open();
    expect(fit).toHaveBeenCalledTimes(1);
  });

  it("fits again when a sighting is expanded after it opened", () => {
    const { el, fit, open } = setup();
    open();
    // `toggle` does not bubble: dispatch it on the <details>, as the browser does.
    el.querySelector("details")!.dispatchEvent(new Event("toggle"));
    expect(fit).toHaveBeenCalledTimes(2);
  });

  it("does not fit on a toggle before it has opened", () => {
    const { el, fit } = setup();
    el.querySelector("details")!.dispatchEvent(new Event("toggle"));
    expect(fit).not.toHaveBeenCalled();
  });
});
