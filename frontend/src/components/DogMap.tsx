import { useEffect, useRef } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { MappableSighting } from "../api";
import { processingLabel } from "../processing";
import { formatTaken, formatTakenDay } from "../formatWhen";
import { speciesNoun } from "../species";
import { locateQuietly } from "../capture/geolocate";
import { homeFrame, type Place } from "./mapFrame";

const BANGALORE: [number, number] = [77.59, 12.97];
const SOURCE_ID = "sightings";

// CARTO basemaps: vector, no API key, free with attribution. Replaces the raw
// OSM raster tiles, which carried full road-atlas detail in colours that fought
// the warm paper palette -- the map competed with the sightings instead of
// sitting behind them. Positron/Dark Matter are deliberately desaturated so the
// data reads first; `.map-canvas` warms them toward the cream palette.
//
// Still not a production licence decision: CARTO's free tier has usage limits.
// A self-hosted Protomaps .pmtiles removes the third party entirely if that
// matters later -- tracked in GitHub issue #2.
const BASEMAP_LIGHT = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json";
const BASEMAP_DARK = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

export function basemapStyle(): string {
  const dark =
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  return dark ? BASEMAP_DARK : BASEMAP_LIGHT;
}

const TAG_LABELS: Record<string, string> = {
  male: "♂ male",
  female: "♀ female",
  left: "notched-left",
  right: "notched-right",
  healthy: "healthy",
  injured: "injured",
};

/** Full escape, including quotes: these values land in attributes as well as
 * text. The previous version escaped only `<` in the note, which stops a tag
 * but not an attribute break-out. */
export function esc(s: string): string {
  return s.replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!,
  );
}

/** GeoJSON properties must be flat primitives -- anything nested is stringified
 * on the way through the tile pipeline, so the tags are flattened here rather
 * than passing `attrs` through as an object. */
function toFeature(s: MappableSighting): GeoJSON.Feature<GeoJSON.Point> {
  const attrs = s.attrs || {};
  const tags = ([attrs.sex, attrs.ear_notch, attrs.condition] as (string | undefined)[])
    .filter((v): v is string => !!v && v !== "unsure" && v !== "none")
    .map((v) => TAG_LABELS[v] ?? v);
  return {
    type: "Feature",
    geometry: { type: "Point", coordinates: [s.lng as number, s.lat as number] },
    properties: {
      id: s.id,
      processing_state: s.processing_state ?? "legacy",
      thumb: s.photos[0]?.thumb_url ?? "",
      species: s.species ?? "",
      // Local midnight, so the day reads the same in every timezone.
      time: s.day ? formatTakenDay(`${s.day}T00:00:00`, s.date_precision) : formatTaken(s.captured_at, s.date_precision),
      note: attrs.note ?? "",
      tags: tags.join("|"),
      // Who logged it, shown on tapping a sighting and never on the pin
      // itself. Empty for the viewer's own sightings and for /dex responses,
      // where "who" is never in question.
      observer: s.mine === false && s.observer ? s.observer : "",
      // "area" means the server collapsed this to a grid cell because the
      // viewer did not photograph this animal. Carried through so the pin can
      // look different and the popup can say so -- a coarse point drawn as a
      // confident pin is a claim the server never made.
      precision: s.precision ?? "exact",
      approx_km: s.cell_m ? (s.cell_m / 1000).toFixed(s.cell_m % 1000 === 0 ? 0 : 1) : "",
    },
  };
}

export function popupHtml(p: Record<string, string>): string {
  const tags = p.tags ? p.tags.split("|") : [];
  const status = processingLabel(p.processing_state);
  // Said plainly rather than implied by a softer pin. Someone reading this map
  // is deciding whether they can go and find this dog, and the honest answer
  // for another person's sighting is "not from here".
  const approx =
    p.precision === "area"
      ? `<div class="popup-approx">somewhere in this ~${esc(p.approx_km || "1")} km area</div>`
      : "";
  return `
    <div class="map-popup">
      ${p.thumb ? `<img src="${esc(p.thumb)}" alt="${speciesNoun(p.species)} sighting" />` : `<div class="media-placeholder">${esc(status ?? "Preview unavailable")}</div>`}
      ${p.thumb && status ? `<div class="processing-status">${esc(status)}</div>` : ""}
      <div class="time">${esc(p.time)}</div>
      ${approx}
      ${p.observer ? `<div class="popup-by">logged by ${esc(p.observer)}</div>` : ""}
      ${p.note ? `<div class="popup-note">${esc(p.note)}</div>` : ""}
      ${
        tags.length
          ? `<div class="popup-tags">${tags
              .map((t) => `<span class="tag">${esc(t)}</span>`)
              .join("")}</div>`
          : ""
      }
      ${
        // Only on someone else's sighting -- reporting your own is not a thing
        // anyone wants, and deleting it is a different feature. `p.id` is
        // required too: the button carries the id it would report, so without
        // one there is nothing for the delegated handler to act on.
        p.observer && p.id
          ? `<div class="popup-actions"><button type="button" class="popup-report" data-report="${esc(p.id)}">report</button>` +
            `<button type="button" class="popup-report" data-block="${esc(p.id)}">block</button></div>`
          : ""
      }
    </div>`;
}

export interface Box { left: number; top: number; right: number; bottom: number }

/** Room to leave between an open popup and the frame's edge. The bottom is
 * larger because the attribution pill sits on it and would otherwise cover the
 * popup's last row. */
const FIT_MARGIN = { top: 8, right: 8, bottom: 36, left: 8 };

/** How far the popup has to move, on screen, to lie inside the frame.
 *
 * MapLibre picks which side of the pin a popup opens on, but never moves the
 * map, so a pin near an edge opened a popup that the frame (`overflow: hidden`)
 * then cut off. A popup that is larger than the frame on an axis cannot fit; it
 * is aligned to the top/left so its start is what stays visible (its content is
 * capped and scrolls, see `fitPopup`). Pure, so it can be tested without a map.
 */
export function popupShift(popup: Box, frame: Box, m = FIT_MARGIN): [number, number] {
  const axis = (lo: number, hi: number, frameLo: number, frameHi: number, mLo: number, mHi: number) => {
    const minLo = frameLo + mLo;
    const maxHi = frameHi - mHi;
    if (hi - lo > maxHi - minLo) return minLo - lo;
    if (lo < minLo) return minLo - lo;
    if (hi > maxHi) return maxHi - hi;
    return 0;
  };
  return [
    axis(popup.left, popup.right, frame.left, frame.right, m.left, m.right),
    axis(popup.top, popup.bottom, frame.top, frame.bottom, m.top, m.bottom),
  ];
}

/** Bring a just-opened popup fully into view: cap its height to the frame (so a
 * tall one scrolls instead of being cut), then pan the map by whatever is left
 * over. The popup is anchored to its pin, so it travels with the pan. */
function fitPopup(map: maplibregl.Map, popup: maplibregl.Popup): void {
  const el = popup.getElement();
  if (!el) return;
  const frame = map.getContainer().getBoundingClientRect();
  const content = el.querySelector<HTMLElement>(".maplibregl-popup-content");
  if (content) {
    // The tip (about 10px) and the margins are not part of the content box.
    const room = frame.height - FIT_MARGIN.top - FIT_MARGIN.bottom - 10;
    content.style.maxHeight = `${Math.max(room, 120)}px`;
    content.style.overflowY = "auto";
  }
  const r = el.getBoundingClientRect();
  const [dx, dy] = popupShift(r, frame);
  // panBy moves the camera, so the content (and the popup) go the other way.
  if (dx || dy) map.panBy([-dx, -dy], { duration: 250 });
}

/** The slice of a MapLibre popup that `fitOnOpenAndGrowth` needs. */
export interface PopupLike {
  on(event: "open", cb: () => void): unknown;
  getElement(): HTMLElement | undefined;
}

/** Run `fit` once the popup has been laid out after opening, and again whenever
 * it grows. The overlap chooser opens with every sighting collapsed in a
 * `<details>`; expanding one makes the popup taller, which can push its bottom
 * (and the report button) back outside the frame. `toggle` does not bubble, so
 * it is caught in the capture phase. The listener lives on the popup's element,
 * which MapLibre discards on close and rebuilds on the next open, so there is
 * nothing to clean up.
 *
 * It waits two animation frames, not `open` itself: MapLibre only positions the
 * popup on its next render, so measuring at `open` measures the wrong place. */
export function fitOnOpenAndGrowth(popup: PopupLike, fit: () => void): void {
  const schedule = () => requestAnimationFrame(() => requestAnimationFrame(fit));
  popup.on("open", () => {
    schedule();
    popup.getElement()?.addEventListener("toggle", schedule, true);
  });
}

export function colocatedGroups(sightings: MappableSighting[]): Map<string, MappableSighting[]> {
  const groups = new Map<string, MappableSighting[]>();
  for (const sighting of sightings) {
    if (sighting.lat == null || sighting.lng == null) continue;
    const key = JSON.stringify([sighting.lng, sighting.lat]);
    const group = groups.get(key) ?? [];
    group.push(sighting);
    groups.set(key, group);
  }
  return groups;
}

export function overlapPopupHtml(sightings: MappableSighting[]): string {
  return `<div class="overlap-chooser"><strong>${sightings.length} sightings at this map location</strong><p>Choose an observation. These are not necessarily distinct identified animals.</p>${sightings.map((s, index) => {
    const props = toFeature(s).properties as Record<string, string>;
    return `<details><summary>${props.thumb ? `<img src="${esc(props.thumb)}" alt="" />` : ""}Sighting ${index + 1} · ${esc(props.time)}</summary>${popupHtml(props)}</details>`;
  }).join("")}</div>`;
}

function pinEl(p: Record<string, string>): HTMLElement {
  const el = document.createElement("div");
  // A coarsened sighting gets a soft, dashed edge so the map reads as "roughly
  // here" at a glance, before anyone taps. The popup says it in words too.
  el.className = p.precision === "area" ? "photo-pin photo-pin-approx" : "photo-pin";
  if (p.thumb) {
    const img = document.createElement("img");
    img.src = p.thumb;
    img.alt = `${speciesNoun(p.species)} sighting`;
    el.appendChild(img);
  } else {
    el.textContent = p.processing_state === "failed" ? "!" : p.processing_state === "no_animal" ? "—" : "…";
    el.setAttribute("aria-label", processingLabel(p.processing_state) ?? "Preview unavailable");
    el.title = processingLabel(p.processing_state) ?? "Preview unavailable";
    el.classList.add("photo-pin-fallback");
  }
  return el;
}

function clusterEl(count: number): HTMLElement {
  const el = document.createElement("div");
  // Three sizes rather than a continuous scale: a bubble still has to hold a
  // legible number, so it can't shrink freely the way a photo could.
  const size = count < 10 ? "sm" : count < 50 ? "md" : "lg";
  el.className = `cluster-pin cluster-${size}`;
  el.innerHTML = `<span class="cluster-count">${count}</span><span class="cluster-paw">🐾</span>`;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `${count} sightings — zoom in to separate them`);
  return el;
}

export default function DogMap({
  sightings,
  onReport,
  onBlock,
}: {
  sightings: MappableSighting[];
  /** Called with a sighting id when someone taps `report` in its popup.
   * Omitted on surfaces where reporting makes no sense (your own dex). */
  onReport?: (sightingId: string) => void;
  /** Called with a sighting id when someone taps `block` (#180). */
  onBlock?: (sightingId: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  // Read inside a listener registered once, which would otherwise close over
  // the first render's handler forever.
  const onReportRef = useRef(onReport);
  onReportRef.current = onReport;
  const onBlockRef = useRef(onBlock);
  onBlockRef.current = onBlock;
  // Read inside map callbacks, which are registered once and would otherwise
  // close over the first render's sightings forever.
  const sightingsRef = useRef(sightings);
  sightingsRef.current = sightings;
  // Whether the opening frame has been set, and whether the person has since
  // taken hold of the map. Once they have, nothing here moves it again.
  const framedRef = useRef(false);
  const touchedRef = useRef(false);
  const hereRef = useRef<Place | null>(null);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    framedRef.current = false;
    touchedRef.current = false;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: basemapStyle(),
      center: BANGALORE,
      zoom: 11,
      attributionControl: { compact: true },
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    // The way back to "around me" after wandering off, and the only route to it
    // where the device will not report a position unasked (see locateQuietly).
    // It asks for permission when tapped, never on opening the map.
    map.addControl(
      new maplibregl.GeolocateControl({
        positionOptions: { enableHighAccuracy: true },
        trackUserLocation: false,
      }),
      "top-right",
    );

    // One delegated listener on the container rather than wiring each popup as
    // it opens. Popups are created and destroyed constantly as markers come in
    // and out of view, and per-popup listeners leak with them.
    const container = containerRef.current;
    const onClick = (e: MouseEvent) => {
      const el = e.target as HTMLElement | null;
      const id = el?.closest?.("[data-report]")?.getAttribute("data-report");
      if (id) onReportRef.current?.(id);
      const blocked = el?.closest?.("[data-block]")?.getAttribute("data-block");
      if (blocked) onBlockRef.current?.(blocked);
    };
    container.addEventListener("click", onClick);
    // Any press, scroll or key on the map counts as taking hold of it. Caught
    // on the container, in the capture phase, because half the ways of moving
    // the map (a cluster bubble, a pin, the zoom buttons) are DOM elements that
    // move the camera from code and never raise a user-originated map event.
    const onTouch = () => { touchedRef.current = true; };
    const TOUCHES = ["pointerdown", "wheel", "keydown"] as const;
    for (const type of TOUCHES) container.addEventListener(type, onTouch, true);

    // Usually back before the style has loaded, in which case the opening frame
    // simply uses it. When it loses that race the map re-frames once, and only
    // if it is still exactly where it was put.
    let gone = false;
    void locateQuietly().then((here) => {
      if (gone || !here) return;
      hereRef.current = here;
      if (!framedRef.current || touchedRef.current) return;
      const frame = homeFrame(sightingsRef.current, here);
      if (frame.anchor === "here") fitTo(map, frame.points);
    });

    map.on("load", () => {
      map.addSource(SOURCE_ID, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
        cluster: true,
        // Roughly two pin-widths, so photos merge only once they'd actually
        // overlap rather than while there's still room between them.
        clusterRadius: 70,
        // Past this zoom, exact overlaps share a chooser at the real coordinate.
        clusterMaxZoom: 17,
      });

      // querySourceFeatures only returns what's in loaded tiles, and tiles are
      // only loaded for sources some layer references. These exist purely to
      // pull the data through; the visible markers are DOM elements.
      map.addLayer({
        id: "sightings-hit",
        type: "circle",
        source: SOURCE_ID,
        paint: { "circle-radius": 1, "circle-opacity": 0 },
      });

      const markers: Record<string, maplibregl.Marker> = {};
      const signatures: Record<string, string> = {};
      let onScreen: Record<string, maplibregl.Marker> = {};

      const updateMarkers = () => {
        const grouped = colocatedGroups(sightingsRef.current);
        const byId = new Map([...grouped.entries()].flatMap(([key, group]) => group.map((s) => [s.id, { key, group }] as const)));
        const next: Record<string, maplibregl.Marker> = {};
        for (const f of map.querySourceFeatures(SOURCE_ID)) {
          const coords = (f.geometry as GeoJSON.Point).coordinates as [number, number];
          const props = (f.properties ?? {}) as Record<string, string> & {
            cluster?: boolean;
            cluster_id?: number;
            point_count?: number;
          };
          // Keyed so the same feature arriving from two overlapping tiles
          // reuses one marker instead of stacking duplicates.
          const entry = props.cluster ? undefined : byId.get(props.id);
          const coordinateKey = entry?.key ?? JSON.stringify(coords);
          const colocated = entry?.group ?? [];
          if (entry) { coords[0] = colocated[0].lng!; coords[1] = colocated[0].lat!; }
          const key = props.cluster ? `c${props.cluster_id}` : colocated.length > 1 ? `g${coordinateKey}` : `s${props.id}`;
          if (next[key]) continue;

          const signature = JSON.stringify([coords, props.cluster ? props : colocated.length > 1 ? colocated : props]);
          let marker: maplibregl.Marker | undefined = markers[key];
          if (marker && signatures[key] !== signature) {
            marker.remove();
            delete markers[key];
            delete onScreen[key];
            marker = undefined;
          }
          if (!marker) {
            signatures[key] = signature;
            if (props.cluster) {
              const el = clusterEl(props.point_count ?? 0);
              const clusterId = props.cluster_id as number;
              el.addEventListener("click", () => {
                const src = map.getSource(SOURCE_ID) as maplibregl.GeoJSONSource;
                // Zoom to exactly where this cluster splits -- guessing a
                // zoom step either overshoots or leaves it clustered.
                src
                  .getClusterExpansionZoom(clusterId)
                  .then((zoom) => map.easeTo({ center: coords, zoom, duration: 500 }))
                  .catch(() => {});
              });
              marker = new maplibregl.Marker({ element: el }).setLngLat(coords);
            } else {
              const el = pinEl(props);
              if (colocated.length > 1) {
                const count = document.createElement("span");
                count.className = "overlap-count";
                count.textContent = String(colocated.length);
                el.appendChild(count);
              }
              el.tabIndex = 0;
              el.setAttribute("role", "button");
              el.setAttribute("aria-label", colocated.length > 1 ? `Choose from ${colocated.length} sightings at this location` : "Open sighting");
              const popup = new maplibregl.Popup({ offset: 18, maxWidth: "340px" }).setHTML(colocated.length > 1 ? overlapPopupHtml(colocated) : popupHtml(props));
              fitOnOpenAndGrowth(popup, () => fitPopup(map, popup));
              marker = new maplibregl.Marker({ element: el })
                .setLngLat(coords)
                .setPopup(popup);
              const accessibleMarker = marker;
              el.addEventListener("keydown", (event) => {
                if (event.key === "Enter" || event.key === " ") { event.preventDefault(); accessibleMarker.togglePopup(); }
              });
            }
            markers[key] = marker;
          }
          next[key] = marker;
          if (!onScreen[key]) marker.addTo(map);
        }
        for (const key of Object.keys(onScreen)) {
          if (!next[key]) {
            onScreen[key].remove();
            delete markers[key];
            delete signatures[key];
          }
        }
        onScreen = next;
      };

      map.on("render", () => {
        if (map.isSourceLoaded(SOURCE_ID)) updateMarkers();
      });

      framedRef.current = applyData(map, sightingsRef.current, hereRef.current);
    });

    return () => {
      gone = true;
      container.removeEventListener("click", onClick);
      for (const type of TOUCHES) container.removeEventListener(type, onTouch, true);
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.isStyleLoaded() || !map.getSource(SOURCE_ID)) return;
    // Frames only until it has managed to once: the first batch can be all
    // unlocated sightings, and the map should still open on the first one that
    // has a place rather than stay parked on the default centre.
    const settled = framedRef.current || touchedRef.current;
    const framed = applyData(map, sightings, settled ? undefined : hereRef.current);
    framedRef.current ||= framed;
  }, [sightings]);

  return <div ref={containerRef} className="map-wrap" />;
}

/** Push the current sightings into the source and, when `here` is passed (a
 * place, or null for "not known"), open on their neighbourhood. Returns
 * whether it framed anything.
 *
 * Framing only once is deliberate: re-framing on every refresh would yank the
 * map out from under someone who had panned somewhere deliberately. */
function applyData(map: maplibregl.Map, sightings: MappableSighting[], here?: Place | null): boolean {
  const geoed = sightings.filter((s) => s.lat != null && s.lng != null);
  const src = map.getSource(SOURCE_ID) as maplibregl.GeoJSONSource | undefined;
  if (!src) return false;
  src.setData({ type: "FeatureCollection", features: geoed.map(toFeature) });

  if (here === undefined) return false;
  const frame = homeFrame(geoed, here);
  if (frame.anchor === "none") return false;
  fitTo(map, frame.points);
  return true;
}

/** A lone sighting is centred at neighbourhood zoom; several are fitted, and
 * `maxZoom` stops a tight knot of them from slamming to street level. */
function fitTo(map: maplibregl.Map, points: [number, number][]): void {
  if (points.length === 1) {
    map.jumpTo({ center: points[0], zoom: 15 });
    return;
  }
  const bounds = new maplibregl.LngLatBounds();
  for (const p of points) bounds.extend(p);
  map.fitBounds(bounds, { padding: 56, maxZoom: 15, duration: 0 });
}
