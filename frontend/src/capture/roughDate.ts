import type { DatePrecision, Season } from "../formatWhen";

/** A date someone gave: a wall-clock time, and how exactly they knew it. */
export interface GivenDate { local: string; precision: DatePrecision }

const pad = (n: number) => String(n).padStart(2, "0");
export function toLocal(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** First month of each season, and how many months it lasts. */
const SEASONS: Record<Season, [number, number]> = { summer: [2, 3], monsoon: [5, 4], autumn: [9, 2], winter: [11, 3] };

/** The middle of a period, which is the least wrong single instant to sort it
 * by. In a period still running it is now, so nothing lands in the future.
 * Null when the period has not begun. */
function middle(start: Date, end: Date, precision: DatePrecision, now: Date): GivenDate | null {
  if (!Number.isFinite(+start) || start > now) return null;
  return { local: toLocal(new Date(Math.min((+start + +end) / 2, +now))), precision };
}

export function givenDay(day: string, now = new Date()): GivenDate | null {
  const [y, m, d] = day.split("-").map(Number);
  return middle(new Date(y, m - 1, d), new Date(y, m - 1, d + 1), "day", now);
}
export function givenMonth(year: number, month: number, now = new Date()): GivenDate | null {
  return middle(new Date(year, month, 1), new Date(year, month + 1, 1), "month", now);
}
/** `winter 2023` is the one that begins in December 2023. */
export function givenSeason(year: number, season: Season, now = new Date()): GivenDate | null {
  const [first, months] = SEASONS[season];
  return middle(new Date(year, first, 1), new Date(year, first + months, 1), "season", now);
}
export function givenYear(year: number, now = new Date()): GivenDate | null {
  return middle(new Date(year, 0, 1), new Date(year + 1, 0, 1), "year", now);
}
