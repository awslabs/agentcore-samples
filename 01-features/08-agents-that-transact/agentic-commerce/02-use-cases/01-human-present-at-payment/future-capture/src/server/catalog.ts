/**
 * The mock merchant: a kitchen shop where some products are out of stock.
 *
 * Prices and stock live on the server. The store controls on the page bring a product back in
 * stock or sell it out, standing in for the merchant's inventory system. The shop is mocked; the
 * payment path is real.
 */
import type { Money } from "./starter.js";

/** The store's name. The page shows it, and the buyer approves the purchase from it. */
export const STORE_NAME = "AnyCompany Kitchen";

export type Product = {
  readonly id: string;
  readonly name: string;
  readonly description: string;
  readonly tags: readonly string[];
  /** The price, in whole cents. */
  readonly priceCents: number;
  inStock: boolean;
};

/** The products, and their stock when the demo starts. */
const PRODUCTS: readonly Product[] = [
  { id: "KT-ESPRESSO", name: "Espresso machine", description: "15-bar pump with a steam wand.", tags: ["coffee", "machine", "appliance"], priceCents: 24900, inStock: true },
  { id: "KT-MIXER", name: "Stand mixer", description: "5-quart bowl with a whisk, a paddle and a dough hook.", tags: ["baking", "appliance"], priceCents: 32900, inStock: false },
  { id: "KT-KNIFE", name: "Chef's knife, 8-inch", description: "Forged steel blade with a wooden handle.", tags: ["knife", "cooking"], priceCents: 8900, inStock: false },
  { id: "KT-KETTLE", name: "Gooseneck kettle", description: "1-litre kettle with a thermometer in the lid.", tags: ["coffee", "tea", "kettle"], priceCents: 7900, inStock: true },
];

export class Catalog {
  private readonly products: Product[];

  constructor() {
    this.products = PRODUCTS.map((product) => ({ ...product }));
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
        product.tags.some((tag) => tag.toLowerCase().includes(q)),
    );
  }

  /** What the store controls do: bring a product back in stock, or sell it out. */
  setStock(id: string, inStock: boolean): Product {
    const product = this.get(id);
    if (!product) throw new Error(`unknown product: ${id}`);
    product.inStock = inStock;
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
