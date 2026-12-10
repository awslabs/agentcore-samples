/**
 * The mock merchant: a small theatre, its shows, their performances, and the seat map.
 *
 * Every performance uses the same house: rows A to F, seats 1 to 10 in each row, with an aisle
 * between seats 5 and 6. The front, middle and back rows are priced differently, and some seats
 * are already sold, so choosing seats matters. The theatre is mocked; the payment path is real.
 *
 * Dates are set relative to today, so the listing never goes out of date. The seats sold before
 * the demo starts are fixed for each performance, so every run shows the same map.
 */
import type { Money } from "./starter.js";

/** The store's name. The storefront shows it, and the buyer approves a purchase from it. */
export const STORE_NAME = "AnyCompany Playhouse";

export const ROWS = ["A", "B", "C", "D", "E", "F"] as const;
export type Row = (typeof ROWS)[number];
export const SEATS_PER_ROW = 10;
/** The aisle runs between this seat number and the next. */
export const AISLE_AFTER = 5;

export type Zone = "Front" | "Middle" | "Back";

export function zoneOf(row: Row): Zone {
  if (row === "A" || row === "B") return "Front";
  if (row === "C" || row === "D") return "Middle";
  return "Back";
}

export type Show = {
  id: string;
  name: string;
  description: string;
  /** Price of one seat in each zone. AgentCore records it as the line item amount. */
  prices: Readonly<Record<Zone, Money>>;
  tags: readonly string[];
};

export type Performance = {
  id: string;
  showId: string;
  /** Days from today. */
  daysAhead: number;
  /** Curtain up, 24-hour. */
  time: string;
  /** About this share of the house is sold before the demo starts. */
  soldShare: number;
};

const usd = (value: string): Money => ({ value, currency: "USD" });
const priced = (front: string, middle: string, back: string): Record<Zone, Money> => ({
  Front: usd(front),
  Middle: usd(middle),
  Back: usd(back),
});

export const SHOWS: readonly Show[] = [
  {
    id: "SH-LIGHTHOUSE",
    name: "The Lighthouse Keeper",
    description: "A two-hander about a lighthouse keeper and the stranger who washes up on the rocks.",
    prices: priced("48.00", "38.00", "28.00"),
    tags: ["play", "drama", "theatre"],
  },
  {
    id: "SH-FOLK",
    name: "Winter folk session",
    description: "Fiddle, guitar and harmonies from a local five-piece band.",
    prices: priced("30.00", "25.00", "20.00"),
    tags: ["music", "live", "folk", "concert"],
  },
  {
    id: "SH-MOONFOX",
    name: "The Moon Fox",
    description: "Shadow puppets and live music for ages four and up. About an hour long.",
    prices: priced("16.00", "12.00", "10.00"),
    tags: ["family", "kids", "puppets", "theatre"],
  },
];

export const PERFORMANCES: readonly Performance[] = [
  { id: "PF-LIGHTHOUSE-1", showId: "SH-LIGHTHOUSE", daysAhead: 2, time: "19:30", soldShare: 0.5 },
  { id: "PF-LIGHTHOUSE-2", showId: "SH-LIGHTHOUSE", daysAhead: 3, time: "14:30", soldShare: 0.3 },
  { id: "PF-LIGHTHOUSE-3", showId: "SH-LIGHTHOUSE", daysAhead: 3, time: "19:30", soldShare: 0.7 },
  { id: "PF-FOLK-1", showId: "SH-FOLK", daysAhead: 5, time: "20:00", soldShare: 0.4 },
  { id: "PF-MOONFOX-1", showId: "SH-MOONFOX", daysAhead: 4, time: "11:00", soldShare: 0.6 },
  { id: "PF-MOONFOX-2", showId: "SH-MOONFOX", daysAhead: 4, time: "14:00", soldShare: 0.2 },
];

export function getPerformance(id: string): Performance | undefined {
  return PERFORMANCES.find((performance) => performance.id === id);
}

export function showOf(performance: Performance): Show {
  const show = SHOWS.find((candidate) => candidate.id === performance.showId);
  if (!show) throw new Error(`performance ${performance.id} names an unknown show`);
  return show;
}

/** A seat, parsed from its id, for example "C5". */
export type Seat = { id: string; row: Row; number: number };

/** "C5" → row C, seat 5. Undefined for anything that isn't a seat in the house. */
export function parseSeat(id: string): Seat | undefined {
  const match = /^([A-F])([1-9]|10)$/.exec(id.trim().toUpperCase());
  if (!match) return undefined;
  return { id: `${match[1]}${match[2]}`, row: match[1] as Row, number: Number(match[2]) };
}

/** Every seat in the house, front row first, left to right. */
export function allSeats(): Seat[] {
  return ROWS.flatMap((row) => Array.from({ length: SEATS_PER_ROW }, (_, i) => ({ id: `${row}${i + 1}`, row, number: i + 1 })));
}

/** Seats in map order: front row first, then by seat number. */
export function sortSeats<T extends { row: Row; number: number }>(seats: readonly T[]): T[] {
  return [...seats].sort((a, b) => ROWS.indexOf(a.row) - ROWS.indexOf(b.row) || a.number - b.number);
}

export function seatPrice(performance: Performance, seat: Seat): Money {
  return showOf(performance).prices[zoneOf(seat.row)];
}

/** Whole cents. The order, the hold and the agent all add up prices with this. */
export function cents(money: Money): number {
  return Math.round(Number(money.value) * 100);
}

/** 2850 → "28.50". */
export function fromCents(value: number): string {
  return (value / 100).toFixed(2);
}

/**
 * The seats sold before the demo starts. A fixed hash of the performance and seat decides each
 * one, so the same seats are sold on every run.
 */
export function presoldSeats(performance: Performance): Set<string> {
  return new Set(allSeats().filter((seat) => hashShare(`${performance.id}:${seat.id}`) < performance.soldShare).map((seat) => seat.id));
}

/** FNV-1a with a final mix (so neighbouring seats get unrelated values), scaled to [0, 1). */
function hashShare(text: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  hash ^= hash >>> 16;
  hash = Math.imul(hash, 0x85ebca6b);
  hash ^= hash >>> 13;
  hash = Math.imul(hash, 0xc2b2ae35);
  hash ^= hash >>> 16;
  return (hash >>> 0) / 0x1_0000_0000;
}

/** The performance's date as the store shows it, for example "Sat, Nov 21". */
export function performanceDate(performance: Performance, now: number): string {
  const date = new Date(now);
  date.setDate(date.getDate() + performance.daysAhead);
  return new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric" }).format(date);
}

/** "The Lighthouse Keeper, Sat, Nov 21 at 19:30". */
export function performanceName(performance: Performance, now: number): string {
  return `${showOf(performance).name}, ${performanceDate(performance, now)} at ${performance.time}`;
}

/**
 * Seats in words, row by row: "row C seat 5", "row C seats 5 and 6",
 * "row C seats 5, 6 and 7, and row D seat 2".
 */
export function describeSeats(seats: readonly Seat[]): string {
  const byRow = new Map<Row, number[]>();
  for (const seat of sortSeats(seats)) byRow.set(seat.row, [...(byRow.get(seat.row) ?? []), seat.number]);
  const rows = [...byRow].map(([row, numbers]) =>
    numbers.length === 1 ? `row ${row} seat ${numbers[0]}` : `row ${row} seats ${andList(numbers.map(String))}`,
  );
  return rows.length <= 2 ? rows.join(", and ") : `${rows.slice(0, -1).join(", ")}, and ${rows.at(-1)}`;
}

function andList(items: string[]): string {
  return items.length <= 1 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

/**
 * Case-insensitive match over the show's name, description and tags, optionally capped at a seat
 * price in whole currency units: a performance matches if its cheapest seats are within it. An
 * empty query returns every performance (within any budget).
 */
export function searchPerformances(query?: string, maxPrice?: number): Performance[] {
  const q = query?.trim().toLowerCase();
  return PERFORMANCES.filter((performance) => {
    const show = showOf(performance);
    const matchesQuery =
      !q ||
      show.name.toLowerCase().includes(q) ||
      show.description.toLowerCase().includes(q) ||
      show.tags.some((tag) => tag.includes(q));
    const cheapest = Math.min(...Object.values(show.prices).map((price) => Number(price.value)));
    return matchesQuery && (maxPrice === undefined || cheapest <= maxPrice);
  });
}
