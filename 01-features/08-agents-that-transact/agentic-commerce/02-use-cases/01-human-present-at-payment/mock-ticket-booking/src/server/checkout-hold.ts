/**
 * The hold a checkout request is for, and the order the starter's checkout charges.
 *
 * The starter reads its order from `config.order` more than once while it handles a checkout:
 * once to create the payment intent and again, after AgentCore responds, for the amount it sends
 * the page. The buyer could hold other tickets in between, in another tab. Each checkout request
 * therefore takes the hold, and that hold's order, when it arrives, and every read during that
 * request, including reads after an `await`, returns them. Node's AsyncLocalStorage carries them
 * through the request's asynchronous work, so the starter needs no change.
 *
 * Outside a checkout request, for example `GET /api/cart`, the order is the live hold's.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import type { Hold, HoldDesk, Order } from "./holds.js";

export class CheckoutHold {
  private readonly desk: HoldDesk;
  private readonly requestCopy = new AsyncLocalStorage<{ hold: Hold; order: Order }>();

  constructor(desk: HoldDesk) {
    this.desk = desk;
  }

  /** In a checkout request, the order of the hold it took. Anywhere else, the live hold's order. */
  order(): Order {
    return this.requestCopy.getStore()?.order ?? this.desk.currentOrder();
  }

  /** In a checkout request, the hold it took. Undefined anywhere else. */
  hold(): Hold | undefined {
    return this.requestCopy.getStore()?.hold;
  }

  /** Run `handle` as a checkout for `hold`, with that hold's order as the request's order. */
  run<T>(hold: Hold, handle: () => T): T {
    return this.requestCopy.run({ hold, order: this.desk.orderFor(hold) }, handle);
  }
}
