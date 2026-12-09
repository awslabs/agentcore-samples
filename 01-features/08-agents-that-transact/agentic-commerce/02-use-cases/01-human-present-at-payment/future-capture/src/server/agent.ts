/**
 * The shopping agent.
 *
 * A Strands agent on Amazon Bedrock (Claude Haiku 5.5) turns a shopper's request, such as "get me
 * the stand mixer when it's back in stock", into an order for one product. It has two tools: one
 * searches the shop and one chooses the product. The tools do the deterministic work: the agent
 * can only choose a listed product, and the price is the shop's, never the model's.
 *
 * The agent places the order and stops. It doesn't decide later whether to charge: the shop does
 * that (see orders.ts), for the amount the buyer approved, with nobody at the screen.
 *
 * The tools place nothing. A run records the agent's choice, and the caller places the order only
 * if the run succeeds.
 */
import { Agent, BedrockModel, tool } from "@strands-agents/sdk";
import { z } from "zod";
import { STORE_NAME, usd, type Catalog } from "./catalog.js";
import { OrderError, type OrderDesk } from "./orders.js";

/** Claude Haiku 5.5 through the US cross-Region inference profile. Override with AGENT_MODEL_ID. */
const DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5";

/** The product the agent chose. */
export type Selection = { productId: string };

export type AgentResult = { summary: string; selection: Selection | undefined };

/** What a run records outside the model's view: the agent's choice, and an unexpected tool error. */
export type RunState = { selection?: Selection; failure?: unknown };
export type RunAgent = (prompt: string) => Promise<AgentResult>;

function minutes(n: number): string {
  return n === 1 ? "1 minute" : `${n} minutes`;
}

function systemPrompt(waitMinutes: number): string {
  return [
    `You are the shopping assistant for ${STORE_NAME}, a kitchen shop.`,
    "The shopper asks you to order something for them, usually a product that's out of stock, so it's sent when it's back.",
    "Call search_products, pick the one product that fits, then call order_product with it.",
    "When you have chosen, stop and tell the shopper, in one short paragraph of plain sentences: the product, its price,",
    "and whether it's in stock; that they approve and pay for it next, and their card is only held for that amount, not charged;",
    `and that the shop charges the card when the product is in stock, straight away if it already is, or releases the hold if it isn't back within ${minutes(waitMinutes)} of paying.`,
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
      [product.id, product.name, `$${usd(product.priceCents).value}`, product.inStock ? "in stock" : "out of stock", product.description].join(" | "),
    )
    .join("\n");
}

/** order_product: record the choice if the order could be placed, or say why not. */
export function orderProductText(catalog: Catalog, desk: OrderDesk, run: RunState, input: { productId: string }): string {
  try {
    desk.validate(input.productId);
    const product = catalog.get(input.productId)!;
    run.selection = { productId: product.id };
    return (
      `Chose ${product.name} at $${usd(product.priceCents).value}. It's ${product.inStock ? "in stock" : "out of stock"}. ` +
      "The shopper approves and pays next, and the payment is held until the shop sends it."
    );
  } catch (err) {
    // A call replaces the earlier choice, a failed one included: it leaves nothing chosen, as its reply says.
    delete run.selection;
    // Anything but a refused order is a bug: it goes back to the caller, which fails the run (see
    // guardedOrderProduct), instead of the model hearing about it.
    if (!(err instanceof OrderError)) throw err;
    if (err.code === "PAYMENT_HELD") {
      return "The shopper already has an order with a payment held, so they need to cancel it first. Nothing was chosen.";
    }
    return `No product with ID ${input.productId}. Use search_products to find valid IDs.`;
  }
}

/**
 * order_product as the agent calls it. Strands hands an error thrown from a tool back to the model
 * as the tool's result, and the run carries on. So an unexpected error is recorded on the run
 * instead, the model is told only to stop, and the run fails once the agent ends. The error's
 * message never reaches the model or the shopper.
 */
export function guardedOrderProduct(catalog: Catalog, desk: OrderDesk, run: RunState, input: { productId: string }): string {
  try {
    return orderProductText(catalog, desk, run, input);
  } catch (err) {
    run.failure ??= err;
    return "Something went wrong with the order. Stop now and don't choose anything else.";
  }
}

function shoppingTools(catalog: Catalog, desk: OrderDesk, run: RunState) {
  const searchTool = tool({
    name: "search_products",
    description: "Search the shop by keywords. Returns products as lines of: product ID | name | price in USD | stock | description.",
    inputSchema: z.object({
      query: z.string().optional().describe("Keywords such as 'coffee' or 'knife'. Omit to list everything."),
    }),
    callback: (input) => searchProductsText(catalog, input),
  });

  const orderTool = tool({
    name: "order_product",
    description: "Choose the product to order for the shopper. Calling it again replaces the earlier choice.",
    inputSchema: z.object({
      productId: z.string().describe("The exact product ID from search_products, for example 'KT-MIXER'."),
    }),
    callback: (input) => guardedOrderProduct(catalog, desk, run, input),
  });

  return [searchTool, orderTool];
}

/** A RunAgent for this shop: each call runs the agent once and returns its reply and choice. */
export function createShoppingAgent(catalog: Catalog, desk: OrderDesk): RunAgent {
  return async (prompt) => {
    const run: RunState = {};
    const model = new BedrockModel({
      region: process.env["AWS_REGION"] ?? "us-east-1",
      modelId: process.env["AGENT_MODEL_ID"] ?? DEFAULT_MODEL_ID,
      maxTokens: 1024,
    });
    const agent = new Agent({
      model,
      systemPrompt: systemPrompt(desk.waitMinutes),
      tools: shoppingTools(catalog, desk, run),
      printer: false,
    });
    const result = await agent.invoke(prompt);
    // A tool hit an unexpected error: fail the run, so the route answers AGENT_FAILED and the order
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
