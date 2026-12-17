/**
 * The order a checkout request is for, and the cart the starter's checkout charges.
 *
 * The starter reads its cart from `config.order` more than once while it handles a checkout: once
 * to create the payment intent and again, after AgentCore responds, for the amount it sends the
 * page. The buyer could ask the agent for something else in between, in another tab. Each
 * checkout request therefore takes the order when it arrives, and every read during that request,
 * including reads after an `await`, returns it. Node's AsyncLocalStorage carries it through the
 * request's asynchronous work, so the starter needs no change.
 *
 * Outside a checkout request, for example `GET /api/cart`, the cart is the current order's.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import type { Order, OrderDesk } from "./orders.js";

export class CheckoutOrder {
  private readonly desk: OrderDesk;
  private readonly requestOrder = new AsyncLocalStorage<{ order: Order }>();

  constructor(desk: OrderDesk) {
    this.desk = desk;
  }

  /** In a checkout request, the cart of the order it took. Anywhere else, the current order's. */
  cart() {
    return this.desk.cartFor(this.requestOrder.getStore()?.order ?? this.desk.current());
  }

  /** In a checkout request, the order it took. Undefined anywhere else. */
  order(): Order | undefined {
    return this.requestOrder.getStore()?.order;
  }

  /** Run `handle` as a checkout for `order`. */
  run<T>(order: Order, handle: () => T): T {
    return this.requestOrder.run({ order }, handle);
  }
}
