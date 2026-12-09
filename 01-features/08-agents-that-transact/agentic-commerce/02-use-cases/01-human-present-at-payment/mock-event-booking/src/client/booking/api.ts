/** The storefront's calls to the demo's own backend routes. */

export type Money = { value: string; currency: string };
export type Zone = "Front" | "Middle" | "Back";

export type PerformanceListing = {
  id: string;
  showName: string;
  description: string;
  date: string;
  time: string;
  prices: Record<Zone, Money>;
  seatsLeft: number;
};
export type Listings = { store: { name: string }; holdMinutes: number; performances: PerformanceListing[] };

export type MapSeat = { id: string; number: number; state: "free" | "sold" | "yours" };
export type SeatMap = { aisleAfter: number; rows: { row: string; zone: Zone; price: Money; seats: MapSeat[] }[] };

/** The buyer's most recent hold, as the backend describes it. */
export type HoldView = {
  state: "HELD" | "PAYING" | "BOOKED" | "EXPIRED" | "REPLACED";
  showName: string;
  date: string;
  time: string;
  /** The seats in words, for example "row C seats 5 and 6". */
  seatsText: string;
  seats: { id: string; zone: Zone; price: Money }[];
  total: Money;
  /** While HELD or PAYING, the seconds until the seats go back on sale. */
  secondsLeft: number | null;
  /** While HELD or PAYING, whether a new payment can still start. */
  canStartPayment: boolean;
  bookingReference?: string;
  map: SeatMap;
};

export type AgentBookResult = { summary: string; held: boolean; hold: HoldView | null };

/** The longest request the backend accepts (MAX_PROMPT_CHARS in booking-routes.ts). */
export const MAX_PROMPT_CHARS = 500;

/** A failed call, reduced to the backend's error code. */
export class BookingRequestError extends Error {
  readonly code: string;

  constructor(code: string) {
    super(code);
    this.name = "BookingRequestError";
    this.code = code;
  }
}

async function asJson<T>(res: Response): Promise<T> {
  const data: unknown = await res.json().catch(() => undefined);
  if (!res.ok) {
    const code = (data as { error?: unknown } | undefined)?.error;
    throw new BookingRequestError(typeof code === "string" ? code : `HTTP_${res.status}`);
  }
  return data as T;
}

export async function getListings(): Promise<Listings> {
  return asJson<Listings>(await fetch("/api/performances", { credentials: "include" }));
}

export async function getHold(): Promise<HoldView | null> {
  return (await asJson<{ hold: HoldView | null }>(await fetch("/api/hold", { credentials: "include" }))).hold;
}

export async function runAgent(prompt: string): Promise<AgentBookResult> {
  return asJson<AgentBookResult>(
    await fetch("/api/agent/book", {
      method: "POST",
      credentials: "include",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ prompt }),
    }),
  );
}
