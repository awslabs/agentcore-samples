/**
 * The shopping cart.
 *
 * Each line holds the product's unit price. AgentCore requires the line items (amount ×
 * quantity) to add up to the order total, so the total is summed in integer cents from unit
 * price × quantity rather than stored per line.
 */
import type { CartLine, Money } from "./starter.js";
import { getProduct, type Product } from "./catalog.js";

/** The most of any one product a cart can hold. */
export const MAX_QUANTITY_PER_ITEM = 10;

/** The server-owned order, in the shape the starter template expects for `config.order`. */
export type Order = { lineItems: CartLine[]; totalAmount: Money };

export type CartErrorCode = "UNKNOWN_SKU" | "INVALID_QUANTITY" | "QUANTITY_LIMIT" | "NOT_IN_CART";

export class CartError extends Error {
  readonly code: CartErrorCode;

  constructor(code: CartErrorCode, message: string) {
    super(message);
    this.name = "CartError";
    this.code = code;
  }
}

function checkQuantity(quantity: number): void {
  if (!Number.isInteger(quantity) || quantity < 1) {
    throw new CartError("INVALID_QUANTITY", `quantity must be a positive whole number, got ${String(quantity)}`);
  }
}

export class Cart {
  private readonly quantities = new Map<string, number>();
  private changes = 0;

  /**
   * Goes up on every change. An agent run checks it before it replaces the cart, so a run that
   * started before a payment emptied the cart can't put the paid items back.
   */
  get revision(): number {
    return this.changes;
  }

  isEmpty(): boolean {
    return this.quantities.size === 0;
  }

  /** How many of a product the cart holds. */
  quantityOf(sku: string): number {
    return this.quantities.get(sku) ?? 0;
  }

  /** Add a product, or more of one already in the cart. Only catalog products, in whole numbers, up to the limit. */
  add(sku: string, quantity = 1): Product {
    const product = getProduct(sku);
    if (!product) throw new CartError("UNKNOWN_SKU", `unknown sku: ${sku}`);
    checkQuantity(quantity);
    const next = this.quantityOf(sku) + quantity;
    if (next > MAX_QUANTITY_PER_ITEM) {
      throw new CartError("QUANTITY_LIMIT", `a cart holds at most ${MAX_QUANTITY_PER_ITEM} of one product`);
    }
    this.quantities.set(sku, next);
    this.changes++;
    return product;
  }

  /**
   * Take a product out: `quantity` of it, or all of it when `quantity` is left out. Taking out
   * at least as many as the cart holds removes the line.
   */
  remove(sku: string, quantity?: number): { product: Product; removed: number } {
    const product = getProduct(sku);
    if (!product) throw new CartError("UNKNOWN_SKU", `unknown sku: ${sku}`);
    const held = this.quantityOf(sku);
    if (held === 0) throw new CartError("NOT_IN_CART", `not in the cart: ${sku}`);
    if (quantity !== undefined) checkQuantity(quantity);
    const removed = quantity === undefined ? held : Math.min(quantity, held);
    if (removed === held) this.quantities.delete(sku);
    else this.quantities.set(sku, held - removed);
    this.changes++;
    return { product, removed };
  }

  /** A separate cart with the same contents. An agent run edits a copy, never the shopper's cart. */
  copy(): Cart {
    const copy = new Cart();
    copy.replaceWith(this);
    return copy;
  }

  /** Replace this cart's contents with another cart's, in one synchronous step. */
  replaceWith(other: Cart): void {
    if (other === this) return;
    this.quantities.clear();
    for (const [sku, quantity] of other.quantities) this.quantities.set(sku, quantity);
    this.changes++;
  }

  /** The order in the starter's shape: unit-price line items and a total summed in cents. */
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

/**
 * The parts of an order that a payment is for: each line's SKU, quantity and unit price, and the
 * total. Two orders with the same key charge the same amount for the same goods.
 */
export function orderKey(order: { lineItems: readonly { sku: string; quantity: number; amount: Money }[]; totalAmount: Money }): string {
  const lines = order.lineItems
    .map((line) => `${line.sku}:${line.quantity}:${line.amount.value}${line.amount.currency}`)
    .sort();
  return `${lines.join(",")}=${order.totalAmount.value}${order.totalAmount.currency}`;
}
