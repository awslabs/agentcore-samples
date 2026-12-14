/**
 * The mock merchant's catalog: generic outdoor gear with no real brands. The catalog is mocked;
 * the payment is real.
 */
import type { Money } from "./starter.js";

export type Product = {
  sku: string;
  name: string;
  description: string;
  /** AgentCore records this as the line item's `amount`: the price of one, not the line total. */
  unitPrice: Money;
};

const product = (sku: string, name: string, price: string, description: string): Product => ({
  sku,
  name,
  description,
  unitPrice: { value: price, currency: "USD" },
});

export const CATALOG: readonly Product[] = [
  product("TR-SHOE-01", "Trail running shoes", "89.00", "Grippy all-terrain trail runners."),
  product("DAYPACK-18L", "18L daypack", "55.00", "Lightweight pack for day hikes."),
  product("BOTTLE-750", "Insulated water bottle, 750 ml", "24.00", "Keeps water cold for 24 hours."),
  product("HEADLAMP-R1", "Rechargeable headlamp", "34.00", "USB-C headlamp, 400 lumens."),
  product("SOCK-MER-2PK", "Merino socks, 2 pack", "22.00", "Cushioned merino-wool hiking socks."),
  product("JACKET-RAIN", "Packable rain jacket", "120.00", "Waterproof shell that packs into its own pocket."),
];

export function getProduct(sku: string): Product | undefined {
  return CATALOG.find((product) => product.sku === sku);
}
