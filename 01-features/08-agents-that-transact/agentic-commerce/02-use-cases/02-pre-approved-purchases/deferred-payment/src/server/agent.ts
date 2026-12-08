/**
 * The shopping agent.
 *
 * A Strands agent on Amazon Bedrock (Claude Haiku 5.5) turns a shopper's request, such as "buy the
 * espresso machine if it drops below $200", into a watch: one product and the most the shopper
 * will pay. It has two tools: one searches the shop and one selects the product and the limit.
 * The tools do the deterministic work: the agent can only choose a listed product, and only a
 * limit from $1.00 up to today's price.
 *
 * The agent sets the watch up and stops. It doesn't decide later whether to buy: the store's
 * rules do that (see watches.ts), within the ceiling the buyer approves, with nobody at the screen.
 *
 * The tools set nothing up. A run records the agent's choice, and the caller sets up the watch
 * only if the run succeeds.
 */
import { Agent, BedrockModel, tool } from "@strands-agents/sdk";
import { z } from "zod";
import { STORE_NAME, usd, type Catalog } from "./catalog.js";
import { WatchError, type WatchDesk } from "./watches.js";

/** Claude Haiku 5.5 through the US cross-Region inference profile. Override with AGENT_MODEL_ID. */
const DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5";

/** The product and limit the agent chose. */
export type Selection = { productId: string; ceilingCents: number };

export type AgentResult = { summary: string; selection: Selection | undefined };

/** What a run records outside the model's view: the agent's choice, and an unexpected tool error. */
export type RunState = { selection?: Selection; failure?: unknown };
export type RunAgent = (prompt: string) => Promise<AgentResult>;

function systemPrompt(watchMinutes: number): string {
  return [
    `You are the shopping assistant for ${STORE_NAME}, a kitchen shop.`,
    "The shopper asks you to buy something later: when its price drops to a limit, or when it's back in stock.",
    "Call search_products, pick the one product that fits, then call watch_product with that product and the most the shopper will pay.",
    "If the shopper gives no price, use today's price as the limit, so the shop buys when the product is in stock at that price or less.",
    "The limit can't be above today's price.",
    "When you have chosen, stop and tell the shopper the product, today's price and stock, and the limit, and that",
    "they approve up to that amount and save a card next, and the shop buys it for them if it's in stock at or below",
    `the limit at any point in the next ${watchMinutes === 1 ? "1 minute" : `${watchMinutes} minutes`}, in one short paragraph of plain sentences.`,
    "If nothing fits, say so briefly and choose nothing.",
    "Refer to products by name. Never mention product IDs or tool names, and don't use Markdown.",
    "Don't ask follow-up questions.",
  ].join(" ");
}

/** search_products: matching products, one per line, for the model to choose from. */
export function searchProductsText(catalog: Catalog, input: { query?: string | undefined }): string {
  const results = catalog.search(input.query);
  if (results.length === 0) return "No matching products.";
  return results
    .map((product) =>
      [product.id, product.name, `$${usd(product.priceCents).value} today`, product.inStock ? "in stock" : "out of stock", product.description].join(" | "),
    )
    .join("\n");
}

/** watch_product: record the choice if the watch could be set up, or say why not. */
export function watchProductText(
  catalog: Catalog,
  desk: WatchDesk,
  run: RunState,
  input: { productId: string; maxPrice: number },
): string {
  // A limit in fractions of a cent is refused, not rounded: the buyer approves the exact amount.
  const cents = input.maxPrice * 100;
  const ceilingCents = Math.abs(cents - Math.round(cents)) < 1e-6 ? Math.round(cents) : Number.NaN;
  try {
    desk.validate(input.productId, ceilingCents);
    const product = catalog.get(input.productId)!;
    run.selection = { productId: product.id, ceilingCents };
    return (
      `Chose ${product.name} with a limit of $${usd(ceilingCents).value}. Today it's $${usd(product.priceCents).value} ` +
      `and ${product.inStock ? "in stock" : "out of stock"}. The shopper approves up to the limit and saves a card next.`
    );
  } catch (err) {
    // A call replaces the earlier choice, a failed one included: it leaves nothing chosen, as its reply says.
    delete run.selection;
    // Anything but a refused watch is a bug: it goes back to the caller, which fails the run
    // (see guardedWatchProduct), instead of the model hearing about the limit.
    if (!(err instanceof WatchError)) throw err;
    switch (err.code) {
      case "UNKNOWN_PRODUCT":
        return `No product with ID ${input.productId}. Use search_products to find valid IDs.`;
      case "LIMIT_ABOVE_PRICE":
        return "The limit can't be above today's price. Nothing was chosen.";
      case "WATCH_ACTIVE":
        return "The shopper already has a watch they've approved, so they need to stop it first. Nothing was chosen.";
      default:
        return "The limit must be at least $1.00, in whole cents. Nothing was chosen.";
    }
  }
}

/**
 * watch_product as the agent calls it. Strands hands an error thrown from a tool back to the model
 * as the tool's result, and the run carries on. So an unexpected error is recorded on the run
 * instead, the model is told only to stop, and the run fails once the agent ends. The error's
 * message never reaches the model or the shopper.
 */
export function guardedWatchProduct(
  catalog: Catalog,
  desk: WatchDesk,
  run: RunState,
  input: { productId: string; maxPrice: number },
): string {
  try {
    return watchProductText(catalog, desk, run, input);
  } catch (err) {
    run.failure ??= err;
    return "Something went wrong with the watch. Stop now and don't choose anything else.";
  }
}

function shoppingTools(catalog: Catalog, desk: WatchDesk, run: RunState) {
  const searchTool = tool({
    name: "search_products",
    description: "Search the shop by keywords. Returns products as lines of: product ID | name | today's price in USD | stock | description.",
    inputSchema: z.object({
      query: z.string().optional().describe("Keywords such as 'coffee' or 'knife'. Omit to list everything."),
    }),
    callback: (input) => searchProductsText(catalog, input),
  });

  const watchTool = tool({
    name: "watch_product",
    description: "Choose the product to buy later and the most the shopper will pay. Calling it again replaces the earlier choice.",
    inputSchema: z.object({
      productId: z.string().describe("The exact product ID from search_products, for example 'KT-KNIFE'."),
      maxPrice: z.number().positive().describe("The most the shopper will pay, in USD, for example 199.99."),
    }),
    callback: (input) => guardedWatchProduct(catalog, desk, run, input),
  });

  return [searchTool, watchTool];
}

/** A RunAgent for this shop: each call runs the agent once and returns its reply and choice. */
export function createShoppingAgent(catalog: Catalog, desk: WatchDesk): RunAgent {
  return async (prompt) => {
    const run: RunState = {};
    const model = new BedrockModel({
      region: process.env["AWS_REGION"] ?? "us-east-1",
      modelId: process.env["AGENT_MODEL_ID"] ?? DEFAULT_MODEL_ID,
      maxTokens: 1024,
    });
    const agent = new Agent({
      model,
      systemPrompt: systemPrompt(desk.watchMinutes),
      tools: shoppingTools(catalog, desk, run),
      printer: false,
    });
    const result = await agent.invoke(prompt);
    // A tool hit an unexpected error: fail the run, so the route answers AGENT_FAILED and any watch
    // stays as it was.
    if (run.failure !== undefined) throw run.failure;
    return { summary: assistantText(result.lastMessage), selection: run.selection };
  };
}

/** The reply to the shopper is in the final message's text blocks. */
function assistantText(message: { readonly content: readonly unknown[] }): string {
  return message.content
    .map((block) =>
      block !== null && typeof block === "object" && "text" in block && typeof (block as { text: unknown }).text === "string"
        ? (block as { text: string }).text
        : "",
    )
    .filter((text) => text.length > 0)
    .join("\n")
    .trim();
}
