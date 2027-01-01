import { describe, expect, it } from "vitest";
import { isAround, whereAround } from "./street";

const here = { lat: 12.9716, lng: 77.5946 };
/** `m` metres north of here. */
const north = (m: number) => ({ lat: here.lat + m / 111_195, lng: here.lng });
const exact = (m: number) => ({ ...north(m), precision: "exact" as const, cell_m: null });
const area = (m: number, cell_m = 1000) => ({ ...north(m), precision: "area" as const, cell_m });

describe("isAround", () => {
  it("takes your own sightings within a kilometre", () => {
    expect(isAround(here, exact(950))).toBe(true);
    expect(isAround(here, exact(1100))).toBe(false);
  });
  it("gives a cell the half-width its centre hides", () => {
    expect(isAround(here, area(1400))).toBe(true);
    expect(isAround(here, area(1600))).toBe(false);
  });
  it("leaves out an animal with no place", () => {
    expect(isAround(here, { lat: null, lng: null, precision: "none" })).toBe(false);
  });
});

describe("whereAround", () => {
  it("gives a rounded distance for an exact sighting", () => {
    expect(whereAround(here, exact(430))).toBe("about 450 m away");
    expect(whereAround(here, exact(20))).toBe("right by you");
  });
  it("never gives a distance to someone else's cell", () => {
    expect(whereAround(here, { ...area(430), place: "Ulsoor, Bengaluru" })).toBe("around Ulsoor");
    expect(whereAround(here, area(430))).toBe("somewhere in a ~1 km area");
  });
  it("gives no distance when the device has not said where it is", () => {
    expect(whereAround(null, { ...exact(430), place: "Ulsoor, Bengaluru" })).toBe("in Ulsoor");
  });
});
