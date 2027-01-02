import { useState } from "react";
import { givenDay, givenMonth, givenSeason, givenYear, toLocal, type GivenDate } from "../capture/roughDate";
import type { DatePrecision, Season } from "../formatWhen";
import "./whenPicker.css";

const KINDS: [DatePrecision, string][] = [
  ["exact", "the day and time"], ["day", "the day"], ["month", "the month"], ["season", "the season"], ["year", "only the year"],
];
const SEASONS: [Season, string][] = [
  ["summer", "Summer (Mar to May)"], ["monsoon", "Monsoon (Jun to Sep)"], ["autumn", "Autumn (Oct, Nov)"], ["winter", "Winter (from Dec)"],
];
const MONTHS = Array.from({ length: 12 }, (_, m) => new Date(2000, m, 1).toLocaleDateString("en-IN", { month: "long" }));
const OLDEST = 1990;

/** When a photo was taken, as exactly as the person knows and no more.
 * Reports null while the answer is missing, and for a period still to come. */
export default function WhenPicker({ id, label, initial = "", kind: startKind = "exact", onChange }: {
  id: string;
  label: string;
  /** A day and time to start from, as `datetime-local` writes it. */
  initial?: string;
  kind?: DatePrecision;
  onChange: (given: GivenDate | null) => void;
}) {
  const now = new Date();
  const [kind, setKind] = useState<DatePrecision>(startKind);
  const [time, setTime] = useState(initial);
  const [day, setDay] = useState(initial.slice(0, 10));
  const [year, setYear] = useState("");
  const [month, setMonth] = useState("");
  const [season, setSeason] = useState("");

  function report(next: Partial<Record<"kind" | "time" | "day" | "year" | "month" | "season", string>>) {
    const v = { kind, time, day, year, month, season, ...next };
    let given: GivenDate | null = null;
    if (v.kind === "exact") given = v.time ? { local: v.time, precision: "exact" } : null;
    else if (v.kind === "day") given = v.day ? givenDay(v.day) : null;
    else if (v.year) {
      if (v.kind === "month" && v.month) given = givenMonth(+v.year, +v.month);
      if (v.kind === "season" && v.season) given = givenSeason(+v.year, v.season as Season);
      if (v.kind === "year") given = givenYear(+v.year);
    }
    onChange(given);
  }

  return (
    <div className="when-picker">
      <label htmlFor={`${id}-kind`}>I know</label>
      <select id={`${id}-kind`} value={kind}
        onChange={(e) => { setKind(e.target.value as DatePrecision); report({ kind: e.target.value }); }}>
        {KINDS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
      {kind === "exact" && (
        <input id={id} type="datetime-local" aria-label={label} value={time} max={toLocal(now)}
          onChange={(e) => { setTime(e.target.value); report({ time: e.target.value }); }} />
      )}
      {kind === "day" && (
        <input type="date" aria-label={label} value={day} max={toLocal(now).slice(0, 10)}
          onChange={(e) => { setDay(e.target.value); report({ day: e.target.value }); }} />
      )}
      {kind === "month" && (
        <select aria-label="Month" value={month} onChange={(e) => { setMonth(e.target.value); report({ month: e.target.value }); }}>
          <option value="">Month</option>
          {MONTHS.map((name, m) => <option key={name} value={m}>{name}</option>)}
        </select>
      )}
      {kind === "season" && (
        <select aria-label="Season" value={season} onChange={(e) => { setSeason(e.target.value); report({ season: e.target.value }); }}>
          <option value="">Season</option>
          {SEASONS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
      )}
      {kind !== "exact" && kind !== "day" && (
        <select aria-label="Year" value={year} onChange={(e) => { setYear(e.target.value); report({ year: e.target.value }); }}>
          <option value="">Year</option>
          {Array.from({ length: now.getFullYear() - OLDEST + 1 }, (_, i) => now.getFullYear() - i).map((y) => <option key={y}>{y}</option>)}
        </select>
      )}
    </div>
  );
}
