/**
 * The booking agent.
 *
 * A Strands agent on Amazon Bedrock (Claude Haiku 5.5) turns a shopper's request into a choice of
 * tickets. It has two tools: one searches the events and one selects tickets to hold. The model
 * decides what fits. The tools do the deterministic work: the agent can only select a listed
 * event, at its listed price, with enough seats left, and at most MAX_TICKETS_PER_HOLD tickets.
 *
 * The tools hold nothing. A run records the agent's selection, and the caller holds those tickets
 * only if the run succeeds, so a checkout never sees a hold the agent is still deciding on.
 */
import { Agent, BedrockModel, tool } from "@strands-agents/sdk";
import { z } from "zod";
import { STORE_NAME, eventDate, searchEvents, totalCents } from "./events.js";
import { HoldError, MAX_TICKETS_PER_HOLD, type HoldDesk } from "./holds.js";

/** Claude Haiku 5.5 through the US cross-Region inference profile. Override with AGENT_MODEL_ID. */
const DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5";

/** The tickets the agent chose. */
export type Selection = { eventId: string; quantity: number };

export type AgentResult = { summary: string; selection: Selection | undefined };
/** What a run records outside the model's view: the agent's choice, and an unexpected tool error. */
export type RunState = { selection?: Selection; failure?: unknown };
export type RunAgent = (prompt: string) => Promise<AgentResult>;

/** "1 minute", "10 minutes". */
const minutes = (n: number): string => (n === 1 ? "1 minute" : `${n} minutes`);

function systemPrompt(holdMinutes: number): string {
  return [
    `You are the booking assistant for ${STORE_NAME}, which sells tickets to local events.`,
    "Find the event that best fits the shopper's request, budget and party size, and select tickets for it.",
    "Call search_events before selecting, and only select event IDs that search_events returned.",
    "Select tickets for one event only. Calling hold_tickets again replaces the earlier selection.",
    `Select at most ${MAX_TICKETS_PER_HOLD} tickets.`,
    "Stay within any budget the shopper gives.",
    "When you have selected tickets, stop and tell the shopper the event, its date and time, how many",
    `tickets, the total, and that the store holds them for ${minutes(holdMinutes)} while they approve`,
    "and start paying, in one short paragraph of plain sentences. If nothing fits, say so briefly and",
    "select nothing.",
    "Refer to events by name. Never mention event IDs or tool names, and don't use Markdown.",
    "Don't ask follow-up questions.",
  ].join(" ");
}

/** search_events: matching events, one per line, for the model to choose from. */
export function searchEventsText(
  desk: HoldDesk,
  input: { query?: string | undefined; maxPrice?: number | undefined },
): string {
  const results = searchEvents(input.query, input.maxPrice);
  if (results.length === 0) return "No matching events.";
  const now = desk.clock();
  return results
    .map((event) => {
      // Count the shopper's own held tickets as free, as hold_tickets does: a new hold replaces them.
      const seats = desk.seatsToHold(event.id);
      const own = seats - desk.seatsLeft(event.id);
      return [
        event.id,
        event.name,
        `${eventDate(event, now)} at ${event.time}`,
        event.venue,
        `$${event.price.value} per ticket`,
        seats === 0 ? "sold out" : own > 0 ? `${seats} seats left, counting the ${own} the shopper holds` : `${seats} seats left`,
        event.description,
      ].join(" | ");
    })
    .join("\n");
}

/**
 * hold_tickets: record the selection if those tickets can be held, or say why not. A call replaces
 * the earlier selection, a failed one included: it leaves nothing selected, as its reply says.
 */
export function holdTicketsText(
  desk: HoldDesk,
  run: RunState,
  input: { eventId: string; quantity: number },
): string {
  try {
    const event = desk.check(input.eventId, input.quantity);
    run.selection = { eventId: event.id, quantity: input.quantity };
    const cents = totalCents(event.price, input.quantity);
    return (
      `Selected ${input.quantity} ${input.quantity === 1 ? "ticket" : "tickets"} for ${event.name} on ` +
      `${eventDate(event, desk.clock())} at ${event.time}, $${(cents / 100).toFixed(2)} in total. ` +
      `The store holds them for ${minutes(desk.holdMinutes)} once you reply.`
    );
  } catch (err) {
    delete run.selection;
    // Anything but a refused hold is a bug: it goes back to the caller, which fails the run (see
    // guardedHoldTickets), instead of the model hearing that the quantity was wrong.
    if (!(err instanceof HoldError)) throw err;
    switch (err.code) {
      case "UNKNOWN_EVENT":
        return `No event with ID ${input.eventId}. Use search_events to find valid IDs.`;
      case "QUANTITY_LIMIT":
        return `A hold takes at most ${MAX_TICKETS_PER_HOLD} tickets. Nothing was selected.`;
      case "NOT_ENOUGH_SEATS":
        return `There aren't ${input.quantity} seats left for that event. Nothing was selected.`;
      case "PAYMENT_IN_PROGRESS":
        return "The shopper is paying for tickets already held, so nothing else can be held now. Nothing was selected.";
      case "INVALID_QUANTITY":
        return "Quantity must be a whole number of at least 1. Nothing was selected.";
    }
  }
}

/**
 * hold_tickets as the agent calls it. Strands hands an error thrown from a tool back to the model
 * as the tool's result, and the run carries on. So an unexpected error is recorded on the run
 * instead, the model is told only to stop, and the run fails once the agent ends. The error's
 * message never reaches the model or the shopper.
 */
export function guardedHoldTickets(
  desk: HoldDesk,
  run: RunState,
  input: { eventId: string; quantity: number },
): string {
  try {
    return holdTicketsText(desk, run, input);
  } catch (err) {
    run.failure ??= err;
    return "Something went wrong with the tickets. Stop now and don't select anything else.";
  }
}

/** The two tools, bound to one run, so the agent's selection lands in that run. */
function bookingTools(desk: HoldDesk, run: RunState) {
  const searchEventsTool = tool({
    name: "search_events",
    description:
      "Search the store's events by keywords and an optional maximum ticket price. Returns matching " +
      "events as lines of: event ID | name | date and time | venue | ticket price in USD | seats left | description.",
    inputSchema: z.object({
      query: z
        .string()
        .optional()
        .describe("Keywords such as 'jazz' or 'workshop'. Omit to list everything."),
      maxPrice: z
        .number()
        .positive()
        .optional()
        .describe("Only return events whose ticket price is at or below this, in USD."),
    }),
    callback: (input) => searchEventsText(desk, input),
  });

  const holdTicketsTool = tool({
    name: "hold_tickets",
    description:
      "Select tickets for one event by its exact event ID. The store holds them once you finish. " +
      "Calling it again replaces the earlier selection.",
    inputSchema: z.object({
      eventId: z.string().describe("The exact event ID from search_events, for example 'EV-JAZZ'."),
      quantity: z
        .number()
        .int()
        .min(1)
        .max(MAX_TICKETS_PER_HOLD)
        .default(1)
        .describe(`How many tickets, from 1 to ${MAX_TICKETS_PER_HOLD}. Defaults to 1.`),
    }),
    callback: (input) => guardedHoldTickets(desk, run, input),
  });

  return [searchEventsTool, holdTicketsTool];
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
