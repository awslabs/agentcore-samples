/**
 * The shopping agent: a Strands agent on Amazon Bedrock (Claude Haiku 5.5) that turns a
 * shopper's request into a cart.
 *
 * The model sees the catalog in its prompt and has one tool, `add_to_cart`. The tool makes the
 * checks the model can't be trusted with: only catalog products, at catalog prices, and at most
 * MAX_QUANTITY_PER_ITEM of each. The agent never calls AgentCore Payments. The buyer checks out
 * the cart it built, and the starter template makes the payment calls (see payment-steps.ts).
 */
import { Agent, BedrockModel, tool } from "@strands-agents/sdk";
import { z } from "zod";
import { STORE_NAME } from "../store.js";
import { CATALOG } from "./catalog.js";
import { Cart, CartError, MAX_QUANTITY_PER_ITEM } from "./cart.js";

/** Claude Haiku 5.5 through the US cross-Region inference profile. Override with AGENT_MODEL_ID. */
const DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5";

const CATALOG_LINES = CATALOG.map(
  (product) => `${product.sku} | ${product.name} | $${product.unitPrice.value} | ${product.description}`,
).join("\n");

const SYSTEM_PROMPT = `You are the shopping assistant for ${STORE_NAME}, an outdoor-gear store.
Build a cart that fits the shopper's request and budget by calling add_to_cart. These are the only
products you can add (SKU | name | unit price in USD | description):
${CATALOG_LINES}

Stay within any budget the shopper gives, and prefer a few well-chosen items over many. Add at most
${MAX_QUANTITY_PER_ITEM} of any one product. When the cart fits the request, stop and tell the shopper
what you added and the total, in one short paragraph of plain sentences. Refer to products by name.
Never mention SKUs or tool names, don't use Markdown, and don't ask follow-up questions.`;

/** What a run records outside the model's view. */
export type RunState = { failure?: unknown };

/**
 * What `add_to_cart` tells the model. Strands turns an error thrown from a tool into the tool's
 * result and lets the run carry on, so an unexpected error is kept on the run instead, and
 * runShoppingAgent throws it when the run ends.
 */
export function addToCartText(cart: Cart, run: RunState, input: { sku: string; quantity: number }): string {
  try {
    const product = cart.add(input.sku, input.quantity);
    return `Added ${input.quantity} x ${product.name}. Cart total is now $${cart.getOrder().totalAmount.value}.`;
  } catch (err) {
    if (!(err instanceof CartError)) {
      run.failure ??= err;
      return "Something went wrong with the cart. Stop now and don't add anything else.";
    }
    return err.code === "UNKNOWN_SKU"
      ? `${input.sku} isn't in the catalog. Nothing was added.`
      : `The cart holds at most ${MAX_QUANTITY_PER_ITEM} of one product. Nothing was added.`;
  }
}

/** Run the agent on one request. Returns its reply for the shopper and the new cart it filled. */
export async function runShoppingAgent(prompt: string): Promise<{ summary: string; cart: Cart }> {
  const cart = new Cart();
  const run: RunState = {};
  const addToCart = tool({
    name: "add_to_cart",
    description: "Add a product to the shopper's cart by its SKU. Returns the cart's running total.",
    inputSchema: z.object({
      sku: z.string().describe("A SKU from the catalog, for example 'TR-SHOE-01'."),
      quantity: z
        .number()
        .int()
        .min(1)
        .max(MAX_QUANTITY_PER_ITEM)
        .default(1)
        .describe(`How many to add, from 1 to ${MAX_QUANTITY_PER_ITEM}.`),
    }),
    callback: (input) => addToCartText(cart, run, input),
  });
  const agent = new Agent({
    model: new BedrockModel({
      region: process.env["AWS_REGION"] ?? "us-east-1",
      modelId: process.env["AGENT_MODEL_ID"] ?? DEFAULT_MODEL_ID,
      maxTokens: 1024,
    }),
    systemPrompt: SYSTEM_PROMPT,
    tools: [addToCart],
    printer: false,
  });

  const result = await agent.invoke(prompt);
  if (run.failure !== undefined) throw run.failure;
  // The text of the agent's final message. Reasoning isn't turned on, so that's only its reply.
  return { summary: result.toString().trim(), cart };
}
