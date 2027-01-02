import { metresBetween, NEIGHBOURHOOD_M, type Place } from "./components/mapFrame";
import type { Precision } from "./api";

/** What "My street" needs to know about where something was seen. */
export interface Seen {
  lat: number | null;
  lng: number | null;
  precision: Precision;
  cell_m?: number | null;
}

/** Whether this was seen around `here`.
 *
 * Someone else's sighting is only known to its grid cell, so it counts when
 * any part of the cell may be within reach: a dog across the road can sit in a
 * cell whose centre is most of a kilometre off. Measured on the coordinate the
 * server chose to show, so it cannot say more than that already does. */
export function isAround(here: Place, s: Seen): boolean {
  if (s.lat == null || s.lng == null) return false;
  const slack = s.precision === "area" ? (s.cell_m ?? 1000) / 2 : 0;
  return metresBetween(here, { lat: s.lat, lng: s.lng }) <= NEIGHBOURHOOD_M + slack;
}

/** Where it was, in words. A distance only for your own exact sighting: to
 * someone else's cell it would be a number about the cell, not the animal. */
export function whereAround(here: Place | null, s: Seen & { place?: string | null }): string {
  if (s.precision === "area") {
    if (s.place) return `around ${s.place.split(",")[0]}`;
    const km = (s.cell_m ?? 1000) / 1000;
    return `somewhere in a ~${Number(km.toFixed(1))} km area`;
  }
  if (here && s.lat != null && s.lng != null) {
    const m = metresBetween(here, { lat: s.lat, lng: s.lng });
    return m < 50 ? "right by you" : `about ${Math.round(m / 50) * 50} m away`;
  }
  return s.place ? `in ${s.place.split(",")[0]}` : "where you logged them";
}
