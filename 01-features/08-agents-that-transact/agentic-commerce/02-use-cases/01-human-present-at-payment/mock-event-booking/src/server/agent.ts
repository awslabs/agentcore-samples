/**
 * The booking agent.
 *
 * A Strands agent on Amazon Bedrock (Claude Haiku 5.5) turns a shopper's request into a choice of
 * seats. It has three tools: one searches the performances, one reads a performance's seat map,
 * and one selects seats to hold. The model decides which performance and which seats fit the
 * request. The tools do the deterministic work: the agent can only select seats that exist and are
 * free, at their listed prices, and at most MAX_SEATS_PER_HOLD of them.
 *
 * The tools hold nothing. A run records the agent's selection, and the caller holds those seats
 * only if the run succeeds, so a checkout never sees a hold the agent is still deciding on.
 */
import { Agent, BedrockModel, tool } from "@strands-agents/sdk";
import { z } from "zod";
import {
  AISLE_AFTER,
  SEATS_PER_ROW,
  STORE_NAME,
  cents,
  describeSeats,
  fromCents,
  getPerformance,
  performanceDate,
  seatPrice,
  searchPerformances,
  showOf,
} from "./playhouse.js";
import { HoldError, MAX_SEATS_PER_HOLD, type HoldDesk } from "./holds.js";

/** Claude Haiku 5.5 through the US cross-Region inference profile. Override with AGENT_MODEL_ID. */
const DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5";

/** The seats the agent chose. */
export type Selection = { performanceId: string; seats: string[] };

export type AgentResult = { summary: string; selection: Selection | undefined };
/** What a run records outside the model's view: the agent's choice, and an unexpected tool error. */
export type RunState = { selection?: Selection; failure?: unknown };
export type RunAgent = (prompt: string) => Promise<AgentResult>;

/** "1 minute", "10 minutes". */
const minutes = (n: number): string => (n === 1 ? "1 minute" : `${n} minutes`);

function systemPrompt(holdMinutes: number): string {
  return [
    `You are the booking assistant for ${STORE_NAME}, a small theatre.`,
    "Find the performance that best fits the shopper's request, budget and party size, then choose seats for it.",
    "Call search_performances first, then seat_map for the performance you choose, and select seats with select_seats.",
    "Only use performance IDs that search_performances returned, and only seats that seat_map lists as free.",
    "Seat a group side by side in one row when the map allows it, unless the shopper asks otherwise.",
    "Follow any preference for the front, middle or back rows, or for aisle seats.",
    `Select seats for one performance only, and at most ${MAX_SEATS_PER_HOLD} seats. Calling select_seats again replaces the earlier selection.`,
    "Stay within any budget the shopper gives.",
    "When you have selected seats, stop and tell the shopper the show, its date and time, the seats by row and",
    `number, the total, and that the store holds them for ${minutes(holdMinutes)} while they approve and start`,
    "paying, in one short paragraph of plain sentences. If nothing fits, say so briefly and select nothing.",
    "Refer to shows by name. Never mention performance IDs or tool names, and don't use Markdown.",
    "Don't ask follow-up questions.",
  ].join(" ");
}

/** search_performances: matching performances, one per line, for the model to choose from. */
export function searchPerformancesText(
  desk: HoldDesk,
  input: { query?: string | undefined; maxPrice?: number | undefined },
): string {
  const results = searchPerformances(input.query, input.maxPrice);
  if (results.length === 0) return "No matching performances.";
  const now = desk.clock();
  return results
    .map((performance) => {
      const show = showOf(performance);
      const seats = desk.seatsLeft(performance.id);
      return [
        performance.id,
        show.name,
        `${performanceDate(performance, now)} at ${performance.time}`,
        `Front rows $${show.prices.Front.value}, middle rows $${show.prices.Middle.value}, back rows $${show.prices.Back.value} per seat`,
        seats > 0 ? `${seats} seats free` : "sold out",
        show.description,
      ].join(" | ");
    })
    .join("\n");
}

/** seat_map: the free seats in each row of one performance, for the model to choose from. */
export function seatMapText(desk: HoldDesk, input: { performanceId: string }): string {
  const performance = getPerformance(input.performanceId);
  if (!performance) return `No performance with ID ${input.performanceId}. Use search_performances to find valid IDs.`;
  const map = desk.seatMap(performance.id);
  const rows = map.rows.map((row) => {
    const free = row.seats.filter((seat) => seat.state === "free").map((seat) => seat.number);
    return `Row ${row.row} (${row.zone.toLowerCase()}, $${row.price.value} per seat): ${free.length > 0 ? `free ${free.join(" ")}` : "no free seats"}`;
  });
  return [
    `Rows A and B are the front, C and D the middle, E and F the back. Seats are numbered 1 to ${SEATS_PER_ROW} from left to right,`,
    `with an aisle between seats ${AISLE_AFTER} and ${AISLE_AFTER + 1}. Seats are side by side when their numbers are`,
    `consecutive in the same row, except ${AISLE_AFTER} and ${AISLE_AFTER + 1}. Aisle seats are 1, ${AISLE_AFTER}, ${AISLE_AFTER + 1} and ${SEATS_PER_ROW}.`,
    ...rows,
  ].join("\n");
}

/**
 * select_seats: record the selection if those seats can be held, or say why not. A call replaces
 * the earlier selection, a failed one included: it leaves nothing selected, as its reply says.
 */
export function selectSeatsText(
  desk: HoldDesk,
  run: RunState,
  input: { performanceId: string; seats: string[] },
): string {
  try {
    const { performance, seats } = desk.check(input.performanceId, input.seats);
    run.selection = { performanceId: performance.id, seats: seats.map((seat) => seat.id) };
    const total = seats.reduce((sum, seat) => sum + cents(seatPrice(performance, seat)), 0);
    return (
      `Selected ${describeSeats(seats)} for ${showOf(performance).name} on ` +
      `${performanceDate(performance, desk.clock())} at ${performance.time}, $${fromCents(total)} in total. ` +
      `The store holds them for ${minutes(desk.holdMinutes)} once you reply.`
    );
  } catch (err) {
    delete run.selection;
    // Anything but a refused hold is a bug: it goes back to the caller, which fails the run (see
    // guardedSelectSeats), instead of the model hearing that no seat was chosen.
    if (!(err instanceof HoldError)) throw err;
    const seats = err.seats.join(", ");
    switch (err.code) {
      case "UNKNOWN_PERFORMANCE":
        return `No performance with ID ${input.performanceId}. Use search_performances to find valid IDs.`;
      case "SEAT_LIMIT":
        return `A hold takes at most ${MAX_SEATS_PER_HOLD} seats. Nothing was selected.`;
      case "INVALID_SEAT":
        return `These aren't seats in the house: ${seats}. Seats are a row letter A to F and a number 1 to ${SEATS_PER_ROW}, for example C5. Nothing was selected.`;
      case "DUPLICATE_SEAT":
        return `These seats were chosen twice: ${seats}. Nothing was selected.`;
      case "SEAT_TAKEN":
        return `These seats aren't free: ${seats}. Call seat_map again and choose free seats. Nothing was selected.`;
      case "PAYMENT_IN_PROGRESS":
        return "The shopper is paying for seats already held, so nothing else can be held now. Nothing was selected.";
      case "NO_SEATS":
        return "Choose at least one seat. Nothing was selected.";
    }
  }
}

/**
 * select_seats as the agent calls it. Strands hands an error thrown from a tool back to the model
 * as the tool's result, and the run carries on. So an unexpected error is recorded on the run
 * instead, the model is told only to stop, and the run fails once the agent ends. The error's
 * message never reaches the model or the shopper.
 */
export function guardedSelectSeats(
  desk: HoldDesk,
  run: RunState,
  input: { performanceId: string; seats: string[] },
): string {
  try {
    return selectSeatsText(desk, run, input);
  } catch (err) {
    run.failure ??= err;
    return "Something went wrong with the seats. Stop now and don't select anything else.";
  }
}

/** The three tools, bound to one run, so the agent's selection lands in that run. */
function bookingTools(desk: HoldDesk, run: RunState) {
  const searchTool = tool({
    name: "search_performances",
    description:
      "Search the theatre's performances by keywords and an optional maximum seat price. Returns matching " +
      "performances as lines of: performance ID | show | date and time | seat prices in USD | seats free | description.",
    inputSchema: z.object({
      query: z
        .string()
        .optional()
        .describe("Keywords such as 'family' or 'music'. Omit to list everything."),
      maxPrice: z
        .number()
        .positive()
        .optional()
        .describe("Only return performances whose cheapest seats cost at most this, in USD per seat."),
    }),
    callback: (input) => searchPerformancesText(desk, input),
  });

  const seatMapTool = tool({
    name: "seat_map",
    description: "List the free seats in each row of one performance, with each row's price and where the aisles are.",
    inputSchema: z.object({
      performanceId: z.string().describe("The exact performance ID from search_performances, for example 'PF-FOLK-1'."),
    }),
    callback: (input) => seatMapText(desk, input),
  });

  const selectSeatsTool = tool({
    name: "select_seats",
    description:
      "Select seats for one performance by their seat IDs. The store holds them once you finish. " +
      "Calling it again replaces the earlier selection.",
    inputSchema: z.object({
      performanceId: z.string().describe("The exact performance ID from search_performances."),
      seats: z
        .array(z.string())
        .min(1)
        .max(MAX_SEATS_PER_HOLD)
        .describe(`From 1 to ${MAX_SEATS_PER_HOLD} seat IDs, each a row letter and a seat number, for example ["C5", "C6"].`),
    }),
    callback: (input) => guardedSelectSeats(desk, run, input),
  });

  return [searchTool, seatMapTool, selectSeatsTool];
}

/** A RunAgent for this store: each call runs the agent once and returns its reply and selection. */
export function createBookingAgent(desk: HoldDesk): RunAgent {
  return async (prompt) => {
    const run: RunState = {};
    const model = new BedrockModel({
      region: process.env["AWS_REGION"] ?? "us-east-1",
      modelId: process.env["AGENT_MODEL_ID"] ?? DEFAULT_MODEL_ID,
      maxTokens: 1024,
    });
    const agent = new Agent({
      model,
      systemPrompt: systemPrompt(desk.holdMinutes),
      tools: bookingTools(desk, run),
      printer: false,
    });
    const result = await agent.invoke(prompt);
    // A tool hit an unexpected error: fail the run, so the route answers AGENT_FAILED and any hold
    // stays as it was.
    if (run.failure !== undefined) throw run.failure;
    return { summary: assistantText(result.lastMessage), selection: run.selection };
  };
}

/**
 * The agent's final message holds a list of content blocks. The reply to the shopper is in its
 * text blocks; tool-use blocks carry no text.
 */
function assistantText(message: { readonly content: readonly unknown[] }): string {
  return message.content
    .map((block) =>
      block !== null &&
      typeof block === "object" &&
      "text" in block &&
      typeof (block as { text: unknown }).text === "string"
        ? (block as { text: string }).text
        : "",
    )
    .filter((text) => text.length > 0)
    .join("\n")
    .trim();
}
