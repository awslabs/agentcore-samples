/**
 * Amazon Pay's return path, shared by the browser and the backend. If you serve the page under a
 * base path, add it here.
 */
export const AMAZON_PAY_RETURN_PATH = "/checkout/return";

export const AMAZON_CHECKOUT_SESSION_ID_PARAM = "amazonCheckoutSessionId";

export const AMAZON_CHECKOUT_SESSION_ID = /^[A-Za-z0-9-]{1,128}$/;
