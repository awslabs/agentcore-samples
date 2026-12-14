/**
 * The payment method a buyer named in their own message, such as "Pay with Amazon Pay".
 *
 * The checkout card selects that method first on "How would you like to pay?", so the buyer only
 * confirms it with Continue. This reads the buyer's text with fixed patterns, never the model's
 * output or the catalog, so neither the agent nor a product description can pick the method. It
 * names a method only when the merchant offers it, and only when exactly one method is named and
 * not ruled out ("not PayPal"), so it never guesses. Selecting is all it does: the buyer's
 * Continue sends the method, and the backend maps it to its connector.
 */
import type { PaymentMethod } from "./starter.js";

const PATTERNS: Record<PaymentMethod, RegExp> = {
  AMAZON_PAY: /\bamazon\s*pay\b/gi,
  PAYPAL: /\bpay\s*pal\b/gi,
  CARD: /\b(?:credit|debit|card|visa|mastercard|amex)\b/gi,
};

/**
 * Words that rule out the method named up to five words after them, such as "not" in "not PayPal"
 * or "won't" in "I won't use PayPal". A bare "but" isn't one: "Sounds good but use PayPal" asks for
 * PayPal, while "anything but", "everything but", "all but" and "any method but" rule it out.
 */
const NEGATION =
  /\b(?:not|no|don'?t|won'?t|can'?t|cannot|never|without|instead of|rather than|(?:anything|everything|all|any \w+) but|except)\b(?:\s+\w+){0,5}\s*$/i;

/**
 * A new clause starts at sentence punctuation, at "so", or at a new "I". That keeps a refusal in
 * the clause it belongs to: "I don't have a card so use PayPal" and "I don't want the card I want
 * PayPal" both ask for PayPal. A refusal in the same clause still wins, as in "I don't want to use
 * PayPal", and a message that names two methods still guesses at neither.
 */
const CLAUSE = /\bso\b|\bI\b|[.!?;,]+/i;

/**
 * Idioms that contain a negation word but ask for the method: "I can't wait to pay with PayPal"
 * and "Can't go wrong with PayPal". Replaced before the clause check, so "can't" isn't read as a
 * refusal.
 */
const POSITIVE_IDIOMS: readonly (readonly [RegExp, string])[] = [
  [/\bcan'?t\s+wait\s+to\b/gi, "want to"],
  [/\bcannot\s+wait\s+to\b/gi, "want to"],
  [/\bcan'?t\s+go\s+wrong\s+with\b/gi, "want"],
  [/\bcannot\s+go\s+wrong\s+with\b/gi, "want"],
];

export function methodNamedByBuyer(text: string, offered: readonly PaymentMethod[]): PaymentMethod | undefined {
  // Phone keyboards type a curly apostrophe (U+2019) in "don’t"; read it as a straight one.
  const message = POSITIVE_IDIOMS.reduce((said, [idiom, plain]) => said.replace(idiom, plain), text.replace(/\u2019/g, "'"));
  const named = new Set<PaymentMethod>();
  for (const clause of message.split(CLAUSE)) {
    for (const method of offered) {
      for (const match of clause.matchAll(PATTERNS[method])) {
        const before = clause.slice(Math.max(0, match.index - 60), match.index);
        if (!NEGATION.test(before)) named.add(method);
      }
    }
  }
  return named.size === 1 ? [...named][0] : undefined;
}
