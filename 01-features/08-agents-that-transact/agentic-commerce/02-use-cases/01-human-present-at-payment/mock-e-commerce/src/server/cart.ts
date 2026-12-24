/**
 * The cart the agent fills and the buyer checks out.
 *
 * AgentCore Payments records each line item's `amount` as the unit price and requires the line
 * items (amount × quantity) to add up to the order total, so the total is summed in whole cents.
 */
import type { CartLine, Money } from "./starter.js";
import { getProduct, type Product } from "./catalog.js";

/** The most of any one product a cart can hold. */
export const MAX_QUANTITY_PER_ITEM = 10;

/** The order in the shape the starter template sends to CreatePaymentIntent. */
export type Order = { lineItems: CartLine[]; totalAmount: Money };

/** Why `add` refused. The agent's tool turns each one into a message for the model. */
export class CartError extends Error {
  readonly code: "UNKNOWN_SKU" | "QUANTITY_LIMIT";

  constructor(code: "UNKNOWN_SKU" | "QUANTITY_LIMIT") {
    super(code);
    this.name = "CartError";
    this.code = code;
  }
}

export class Cart {
  private readonly quantities = new Map<string, number>();

  /**
   * Add a catalog product, or more of one already in the cart. The tool's input schema already
   * limits `quantity` to a whole number from 1 to MAX_QUANTITY_PER_ITEM.
   */
  add(sku: string, quantity: number): Product {
    const product = getProduct(sku);
    if (!product) throw new CartError("UNKNOWN_SKU");
    const next = (this.quantities.get(sku) ?? 0) + quantity;
    if (next > MAX_QUANTITY_PER_ITEM) throw new CartError("QUANTITY_LIMIT");
    this.quantities.set(sku, next);
    return product;
  }

  /** Unit-price line items and a total summed in cents. */
  getOrder(): Order {
    const lineItems: CartLine[] = [];
    let cents = 0;
    for (const [sku, quantity] of this.quantities) {
      const product = getProduct(sku);
      if (!product) continue;
      cents += Math.round(Number(product.unitPrice.value) * 100) * quantity;
      lineItems.push({ sku, name: product.name, quantity, amount: product.unitPrice });
    }
    return { lineItems, totalAmount: { value: (cents / 100).toFixed(2), currency: "USD" } };
  }
}
