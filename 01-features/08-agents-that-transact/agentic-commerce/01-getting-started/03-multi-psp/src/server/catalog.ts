/**
 * The mock merchant: its name and its catalog.
 *
 * Generic coffee gear with no real brands. The demo is about choosing how to pay, not about the
 * merchandise: the catalog is mocked, and the payment path is real.
 */
import type { Money } from "./starter.js";

/** The store's name. The chat shows it, and the buyer approves a purchase from it. */
export const STORE_NAME = "AnyCompany Coffee";

export type Product = {
  sku: string;
  name: string;
  description: string;
  /** Unit price. AgentCore records this as the line item amount; the line total is amount × quantity. */
  unitPrice: Money;
  tags: readonly string[];
};

const usd = (value: string): Money => ({ value, currency: "USD" });

export const CATALOG: readonly Product[] = [
  {
    sku: "BEANS-HOUSE-12",
    name: "House blend beans, 12 oz",
    description: "Medium roast whole beans with chocolate and caramel notes.",
    unitPrice: usd("14.00"),
    tags: ["coffee", "beans", "medium roast"],
  },
  {
    sku: "BEANS-ESPRESSO-12",
    name: "Espresso roast beans, 12 oz",
    description: "Dark roast whole beans for espresso and moka pots.",
    unitPrice: usd("16.00"),
    tags: ["coffee", "beans", "dark roast", "espresso"],
  },
  {
    sku: "BEANS-DECAF-12",
    name: "Decaf beans, 12 oz",
    description: "Water-process decaf, medium roast whole beans.",
    unitPrice: usd("15.50"),
    tags: ["coffee", "beans", "decaf"],
  },
  {
    sku: "MUG-CERAMIC-12",
    name: "Ceramic mug, 12 oz",
    description: "Stoneware mug, dishwasher safe.",
    unitPrice: usd("12.00"),
    tags: ["mug", "cup"],
  },
  {
    sku: "MUG-TRAVEL-16",
    name: "Insulated travel mug, 16 oz",
    description: "Double-wall steel mug with a leak-proof lid.",
    unitPrice: usd("26.00"),
    tags: ["mug", "cup", "travel"],
  },
  {
    sku: "DRIPPER-CERAMIC",
    name: "Pour-over dripper",
    description: "Ceramic cone dripper for one to two cups.",
    unitPrice: usd("22.00"),
    tags: ["pour-over", "brewer"],
  },
  {
    sku: "FILTERS-100",
    name: "Paper filters, 100 pack",
    description: "Cone filters that fit the pour-over dripper.",
    unitPrice: usd("6.00"),
    tags: ["pour-over", "filters", "accessory"],
  },
  {
    sku: "GRINDER-HAND",
    name: "Hand burr grinder",
    description: "Adjustable steel burrs, from espresso fine to French press coarse.",
    unitPrice: usd("45.00"),
    tags: ["grinder", "accessory"],
  },
  {
    sku: "KETTLE-GOOSENECK",
    name: "Gooseneck kettle, 1 L",
    description: "Stovetop kettle with a slow-pour spout for pour-over.",
    unitPrice: usd("39.00"),
    tags: ["kettle", "pour-over"],
  },
  {
    sku: "PRESS-FRENCH-34",
    name: "French press, 34 oz",
    description: "Glass and steel press for eight cups.",
    unitPrice: usd("32.00"),
    tags: ["french press", "brewer"],
  },
];

export function getProduct(sku: string): Product | undefined {
  return CATALOG.find((product) => product.sku === sku);
}

/**
 * Case-insensitive match over name, description and tags, optionally capped at a unit price in
 * whole currency units. An empty query returns the whole catalog (within any budget).
 */
export function searchCatalog(query?: string, maxUnitPrice?: number): Product[] {
  const q = query?.trim().toLowerCase();
  return CATALOG.filter((product) => {
    const matchesQuery =
      !q ||
      product.name.toLowerCase().includes(q) ||
      product.description.toLowerCase().includes(q) ||
      product.tags.some((tag) => tag.toLowerCase().includes(q));
    const withinBudget = maxUnitPrice === undefined || Number(product.unitPrice.value) <= maxUnitPrice;
    return matchesQuery && withinBudget;
  });
}
