/**
 * The mock merchant: a kitchen shop whose prices and stock change.
 *
 * Prices and stock live on the server. The store controls on the page change them, standing in
 * for the merchant's catalogue or inventory system, so a reader can make a price drop or bring an
 * item back in stock. The shop is mocked; the payment path is real.
 */
import type { Money } from "./starter.js";

/** The store's name. The page shows it, and the buyer approves the purchase from it. */
export const STORE_NAME = "AnyCompany Kitchen";

export type Product = {
  readonly id: string;
  readonly name: string;
  readonly description: string;
  readonly tags: readonly string[];
  /** Today's price, in whole cents. */
  priceCents: number;
  inStock: boolean;
};

const PRODUCTS: readonly Omit<Product, "priceCents" | "inStock">[] = [
  { id: "KT-ESPRESSO", name: "Espresso machine", description: "15-bar pump with a steam wand.", tags: ["coffee", "machine", "appliance"] },
  { id: "KT-MIXER", name: "Stand mixer", description: "5-quart bowl with a whisk, a paddle and a dough hook.", tags: ["baking", "appliance"] },
  { id: "KT-KNIFE", name: "Chef's knife, 8-inch", description: "Forged steel blade with a wooden handle.", tags: ["knife", "cooking"] },
  { id: "KT-KETTLE", name: "Gooseneck kettle", description: "1-litre kettle with a thermometer in the lid.", tags: ["coffee", "tea", "kettle"] },
];

/** Prices and stock when the demo starts. */
const START: Readonly<Record<string, { priceCents: number; inStock: boolean }>> = {
  "KT-ESPRESSO": { priceCents: 24900, inStock: true },
  "KT-MIXER": { priceCents: 32900, inStock: true },
  "KT-KNIFE": { priceCents: 8900, inStock: false },
  "KT-KETTLE": { priceCents: 7900, inStock: true },
};

/** The lowest price the store controls accept, in cents. */
export const MIN_PRICE_CENTS = 100;

export class Catalog {
  private readonly products: Product[];

  constructor() {
    this.products = PRODUCTS.map((product) => ({ ...product, ...START[product.id]! }));
  }

  list(): readonly Product[] {
    return this.products;
  }

  get(id: string): Product | undefined {
    return this.products.find((product) => product.id === id);
  }

  /** Case-insensitive match over name, description and tags. An empty query returns everything. */
  search(query?: string): Product[] {
    const q = query?.trim().toLowerCase();
    return this.products.filter(
      (product) =>
        !q ||
        product.name.toLowerCase().includes(q) ||
        product.description.toLowerCase().includes(q) ||
        product.tags.some((tag) => tag.includes(q)),
    );
  }

  /** What the store controls do: set a product's price and stock. */
  update(id: string, change: { priceCents: number; inStock: boolean }): Product {
    const product = this.get(id);
    if (!product) throw new Error(`unknown product: ${id}`);
    if (!Number.isInteger(change.priceCents) || change.priceCents < MIN_PRICE_CENTS) {
      throw new Error("price must be a whole number of cents, at least 100");
    }
    product.priceCents = change.priceCents;
    product.inStock = change.inStock;
    return product;
  }
}

/** 24900 → { value: "249.00", currency: "USD" }. */
export function usd(cents: number): Money {
  return { value: (cents / 100).toFixed(2), currency: "USD" };
}

/** { value: "249.00" } → 24900. */
export function toCents(money: Money): number {
  return Math.round(Number(money.value) * 100);
}
