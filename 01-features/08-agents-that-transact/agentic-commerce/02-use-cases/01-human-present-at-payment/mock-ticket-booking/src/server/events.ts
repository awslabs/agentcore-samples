/**
 * The mock merchant: its name and the events it sells tickets for.
 *
 * The events are generic local events with no real performers or brands. Each has a fixed number
 * of seats, which is what makes holding tickets matter. The events are mocked; the payment path
 * is real.
 *
 * Dates are set relative to today, so the listing never goes out of date.
 */
import type { Money } from "./starter.js";

/** The store's name. The storefront shows it, and the buyer approves a purchase from it. */
export const STORE_NAME = "AnyCompany Events";

export type EventListing = {
  id: string;
  name: string;
  description: string;
  venue: string;
  /** Days from today. */
  daysAhead: number;
  /** Start time at the venue, 24-hour. */
  time: string;
  /** Price of one ticket. AgentCore records this as the line item amount; the line total is amount × quantity. */
  price: Money;
  /** Seats the event has in total. */
  capacity: number;
  tags: readonly string[];
};

const usd = (value: string): Money => ({ value, currency: "USD" });

export const EVENTS: readonly EventListing[] = [
  {
    id: "EV-ACOUSTIC",
    name: "Acoustic evening in the courtyard",
    description: "Three local singer-songwriters, outdoors under string lights.",
    venue: "AnyCompany Hall courtyard",
    daysAhead: 3,
    time: "19:30",
    price: usd("35.00"),
    capacity: 40,
    tags: ["music", "live", "evening", "outdoor"],
  },
  {
    id: "EV-POTTERY",
    name: "Beginner pottery workshop",
    description: "Two hours on the wheel with an instructor. Clay and firing included.",
    venue: "Studio 2",
    daysAhead: 5,
    time: "10:00",
    price: usd("60.00"),
    capacity: 8,
    tags: ["workshop", "craft", "class", "morning"],
  },
  {
    id: "EV-STARS",
    name: "Night sky talk and telescope viewing",
    description: "A short talk, then a look through the society's telescopes if the sky is clear.",
    venue: "AnyCompany Hall rooftop",
    daysAhead: 6,
    time: "20:30",
    price: usd("18.00"),
    capacity: 30,
    tags: ["talk", "science", "evening", "family"],
  },
  {
    id: "EV-JAZZ",
    name: "Jazz quartet: late show",
    description: "Standards and originals from a local quartet. Table seating.",
    venue: "The Basement Room",
    daysAhead: 8,
    time: "21:30",
    price: usd("45.00"),
    capacity: 24,
    tags: ["music", "live", "jazz", "evening"],
  },
  {
    id: "EV-SOURDOUGH",
    name: "Sourdough baking class",
    description: "Mix, shape and bake a loaf, and take home a starter.",
    venue: "Community kitchen",
    daysAhead: 10,
    time: "13:00",
    price: usd("55.00"),
    capacity: 10,
    tags: ["workshop", "food", "class", "afternoon"],
  },
  {
    id: "EV-FILM",
    name: "Family film morning",
    description: "An animated feature on the big screen. Popcorn included.",
    venue: "AnyCompany Hall",
    daysAhead: 4,
    time: "10:30",
    price: usd("8.00"),
    capacity: 60,
    tags: ["film", "family", "kids", "morning"],
  },
];

/** The total for `quantity` tickets, in whole cents. The order, the hold and the agent all use it. */
export function totalCents(price: Money, quantity: number): number {
  return Math.round(Number(price.value) * 100) * quantity;
}

export function getEvent(id: string): EventListing | undefined {
  return EVENTS.find((event) => event.id === id);
}

/** The event's date as the store shows it, for example "Sat, Nov 21". */
export function eventDate(event: EventListing, now: number): string {
  const date = new Date(now);
  date.setDate(date.getDate() + event.daysAhead);
  return new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric" }).format(date);
}

/** How the event is named on a ticket line: its name, date and time. */
export function ticketName(event: EventListing, now: number): string {
  return `${event.name}, ${eventDate(event, now)} at ${event.time}`;
}

/**
 * Case-insensitive match over name, description, venue and tags, optionally capped at a ticket
 * price in whole currency units. An empty query returns every event (within any budget).
 */
export function searchEvents(query?: string, maxPrice?: number): EventListing[] {
  const q = query?.trim().toLowerCase();
  return EVENTS.filter((event) => {
    const matchesQuery =
      !q ||
      event.name.toLowerCase().includes(q) ||
      event.description.toLowerCase().includes(q) ||
      event.venue.toLowerCase().includes(q) ||
      event.tags.some((tag) => tag.includes(q));
    const withinBudget = maxPrice === undefined || Number(event.price.value) <= maxPrice;
    return matchesQuery && withinBudget;
  });
}
