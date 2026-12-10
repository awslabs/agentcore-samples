"""Gateway Lambda tool "Commerce": search_catalog, add_to_cart and checkout (backend layer).

The gateway calls this function only after AgentCore Policy allowed the call. Cedar sees only the
values the agent sends (`item_id`, `quantity`, `expected_total`), one call at a time; this backend
has the final say:
- add_to_cart(item_id, quantity) takes no price. The item must be in the catalog and in stock, and
  the cart's total quantity of it must stay within its cap in ITEM_QUANTITY_CAPS (an item with no cap
  is not allowed). The cart is held server-side in DynamoDB, one per buyer and Runtime session, and
  stores quantities only.
- checkout(cart_id, expected_total) reprices every line from the catalog in integer cents. A
  `cart_id` that is not this buyer's and session's open cart is `cart_not_found`; an `expected_total`
  that differs from the cart total is `total_mismatch`, and Payments is not called. Then the optional
  per-buyer daily limit is reserved, and CreatePaymentIntent is called with one line item per cart
  line (`amount` is the unit price) and `totalAmount` = the sum of amount x quantity. The flow stops
  there: the intent waits in CREATED and no money moves.
The cart cap is not re-checked here: Policy owns it (it caps `expected_total`, which must equal the
cart total). `buyer_id` and `session_id` are set by agent code, never by the model.

The clientToken is stored on the cart (status CHECKING_OUT) before CreatePaymentIntent. CreatePaymentIntent
is retried on 429, 500, 502, 503 and 504 with the same clientToken, within the Lambda's remaining time. When
the outcome stays unknown, the cart stays CHECKING_OUT with its token, and a retried checkout of that cart
reuses the token, so Payments idempotency prevents a second intent. The agent is told to call checkout once
more with the same cart_id to settle it. A CHECKING_OUT cart has no expiresAt, so DynamoDB TTL never deletes
it, and it is never replaced by a new cart. A final error after any retried attempt leaves the cart locked
too, whatever the error, because the earlier attempt may have created an intent. A final error on the first
attempt reopens the cart. A cart locked for LOCK_MAX_AGE_S (24 hours) is reopened by the next checkout or
add_to_cart. Reopening is a conditional write on the locked cart and its token that also bumps the version.

The per-buyer daily limit follows one rule: a checkout's amount counts against the limit once its request is
sent to Payments, whatever the outcome. It is released only when nothing reached Payments: botocore refused the
request locally (ParamValidationError), or the cart write before the call failed. So an intent is never left
uncounted, and a rejected attempt fails closed by using up that much of the day's limit. A checkout that
succeeds marks the cart CHECKED_OUT only while it is still locked with its token; if another call already
checked it out with the same token, that is logged as alreadySaved; if the cart was reopened
(intentAfterReopen), replaced by a new cart (cartReplaced), its state is unknown (cartStateUnknown) or the cart
write failed (cartWriteFailed), the success is logged at WARNING for reconciliation. If the lock write itself
errors, the cart is re-read before any release, because the write may have applied.

Every call writes one redacted JSON log line. Environment (set by setup from config and state):
PAYMENT_MANAGER_ARN, PAYMENT_CONNECTOR_ID, AGENT_NAME, MERCHANT_NAME,
LIMIT_PER_BUYER_DAILY_USD, SPEND_TABLE, CART_TABLE, ITEM_QUANTITY_CAPS (JSON {sku: cap}).
"""

import datetime as dt
import json
import logging
import os
import re
import secrets
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ParamValidationError,
)
from sample import awslog
from sample.redact import redact, redact_text

HERE = Path(__file__).resolve().parent
CATALOG = {item["sku"]: item for item in json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))}
SKU_RE = re.compile(r"^[A-Z0-9-]{3,32}$")
BUYER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
CART_ID_RE = re.compile(r"^cart-[0-9a-f]{20}$")
MAX_USD = Decimal("99999.99")
CENT = Decimal("0.01")
RETRY_DELAYS_S = (1, 2, 4)
RETRYABLE_HTTP = (429, 500, 502, 503, 504)  # the outcome of these is unknown: retry with the same clientToken
# A cart locked this long is reopened by the next checkout or add_to_cart. Its reservation stays counted on its day.
LOCK_MAX_AGE_S = 24 * 3600
PAYMENTS_CONNECT_TIMEOUT_S = 5
PAYMENTS_READ_TIMEOUT_S = 10
ATTEMPT_BUDGET_MS = (PAYMENTS_CONNECT_TIMEOUT_S + PAYMENTS_READ_TIMEOUT_S) * 1000  # one CreatePaymentIntent call
FINISH_BUDGET_MS = 8000  # one DynamoDB follow-up write after Payments answers (connect 3 s + read 5 s)
SEARCH_LIMIT = 10
CART_TTL_S = 3600
ADD_ARGS = frozenset({"item_id", "quantity", "buyer_id", "session_id"})
CHECKOUT_ARGS = frozenset({"cart_id", "expected_total", "buyer_id", "session_id"})
OPEN, CHECKING_OUT, CHECKED_OUT = "OPEN", "CHECKING_OUT", "CHECKED_OUT"
# Keys of context.client_context.custom that may be logged (AWS docs list six).
GATEWAY_CONTEXT_KEYS = (
    "bedrockAgentCoreToolName",
    "bedrockAgentCoreAwsRequestId",
    "bedrockAgentCoreMcpMessageId",
    "bedrockAgentCoreGatewayId",
    "bedrockAgentCoreTargetId",
    "bedrockAgentCoreMessageVersion",
)

LOG = logging.getLogger("cc.tool")
LOG.setLevel(logging.INFO)
logging.getLogger(awslog.LOGGER_NAME).setLevel(logging.INFO)

_clients: dict = {}
_sleep = time.sleep


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class InputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def payments_client():
    """Data-plane client from the bundled Boto3, which includes the AgentCore Payments APIs."""
    if "payments" not in _clients:
        # One attempt per call: this module retries RETRYABLE_HTTP itself with the same clientToken.
        client = boto3.Session().client(
            "bedrock-agentcore",
            config=Config(
                retries={"total_max_attempts": 1},
                read_timeout=PAYMENTS_READ_TIMEOUT_S,
                connect_timeout=PAYMENTS_CONNECT_TIMEOUT_S,
            ),
        )
        _clients["payments"] = awslog.install(client)
    return _clients["payments"]


def dynamodb_client():
    """Cart reads and conditional cart writes, with botocore's standard retries. A retried write that had already
    applied fails its condition, and the callers handle that (cart_busy, the lock re-read, already_saved)."""
    if "dynamodb" not in _clients:
        client = boto3.Session().client("dynamodb", config=Config(read_timeout=5, connect_timeout=3))
        _clients["dynamodb"] = awslog.install(client)
    return _clients["dynamodb"]


def spend_client():
    """The spend counter's ADD in reserve() and release(), with botocore's retries off. ADD isn't idempotent, so a
    retry after a lost response could count or release an amount twice. _spend_update retries only errors that
    prove the write was never applied (throttling, a connection that could not be opened). Any other failure
    fails closed: a reserve refuses the checkout with limit_check_unavailable, and a failed release leaves the
    amount counted."""
    if "spend" not in _clients:
        client = boto3.Session().client(
            "dynamodb",
            config=Config(
                retries={"total_max_attempts": 1},
                read_timeout=SPEND_READ_TIMEOUT_S,
                connect_timeout=SPEND_CONNECT_TIMEOUT_S,
            ),
        )
        _clients["spend"] = awslog.install(client)
    return _clients["spend"]


def amount_string(value, name: str = "expected_total") -> str:
    """Exact 2-decimal string. Values the policy could not have compared exactly are rejected."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError("invalid_input", f"{name} must be a number")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise InputError("invalid_input", f"{name} is not a number") from None
    if not amount.is_finite() or amount <= 0 or amount > MAX_USD:
        raise InputError("invalid_input", f"{name} must be greater than 0 and at most {MAX_USD}")
    if amount != amount.quantize(CENT):
        raise InputError("invalid_input", f"{name} must have at most 2 decimal places")
    return f"{amount:.2f}"


def cents(price: str) -> int:
    return int(Decimal(price) * 100)


def usd(total_cents: int) -> str:
    return f"{Decimal(total_cents) / 100:.2f}"


def _log(level: int, line: dict) -> None:
    LOG.log(level, json.dumps(redact(line), default=str, separators=(",", ":")))


def _gateway_context(custom: dict) -> dict:
    return {k: custom[k] for k in GATEWAY_CONTEXT_KEYS if k in custom and k != "bedrockAgentCoreToolName"}


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _request_id(response: dict) -> str | None:
    return (response or {}).get("ResponseMetadata", {}).get("RequestId")


def search_catalog(event: dict, base: dict) -> dict:
    query = event.get("query", "")
    if not isinstance(query, str) or len(query) > 100:
        _log(logging.INFO, {**base, "event": "input_rejected", "code": "invalid_input"})
        return _error("invalid_input", "query must be a string of at most 100 characters")
    q = query.strip().lower()
    items = [
        dict(item)
        for item in CATALOG.values()
        if not q or q in item["name"].lower() or q in item["sku"].lower() or q in item["description"].lower()
    ]
    _log(logging.INFO, {**base, "event": "catalog_search", "results": len(items[:SEARCH_LIMIT])})
    return {"items": items[:SEARCH_LIMIT]}


def _today() -> str:
    """The UTC day a reservation counts against (the spend table's key suffix)."""
    return _now().date().isoformat()


def _spend_key(buyer_id: str, day: str) -> dict:
    return {"pk": {"S": f"{buyer_id}#{day}"}}


# Errors that prove the spend counter's non-idempotent ADD was never applied, so they are safe to retry:
# DynamoDB rejects a throttled request before applying it, and a connection that could not be opened sent
# nothing. A read timeout, a dropped connection or a 5xx may have applied it, so those are final.
SPEND_THROTTLE_CODES = ("ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded")
SPEND_NOT_SENT = (EndpointConnectionError, ConnectTimeoutError)
SPEND_RETRIES = 5
SPEND_BACKOFF_BASE_S = 0.05
SPEND_BACKOFF_CAP_S = 1.0
# One spend attempt takes at most SPEND_ATTEMPT_S (connect plus read timeout). A retry runs only if it can
# finish by SPEND_BUDGET_S after the first try started, so the whole update, retries included, takes at most
# SPEND_BUDGET_S and an unreachable or slow endpoint can't use up the Lambda's time before CreatePaymentIntent.
SPEND_CONNECT_TIMEOUT_S = 1
SPEND_READ_TIMEOUT_S = 2
SPEND_ATTEMPT_S = SPEND_CONNECT_TIMEOUT_S + SPEND_READ_TIMEOUT_S
SPEND_BUDGET_S = 6.0
_jitter = secrets.SystemRandom()
_monotonic = time.monotonic


def _spend_update(**kwargs) -> None:
    """One spend-counter UpdateItem. Retried up to SPEND_RETRIES times, with full-jitter exponential backoff,
    only when the error proves the write was never applied, and only while a whole attempt still fits
    SPEND_BUDGET_S."""
    deadline = _monotonic() + SPEND_BUDGET_S
    for retry in range(SPEND_RETRIES + 1):
        try:
            spend_client().update_item(**kwargs)
            return
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in SPEND_THROTTLE_CODES:
                raise
            error = e
        except SPEND_NOT_SENT as e:
            error = e
        delay_s = _jitter.uniform(0, min(SPEND_BACKOFF_CAP_S, SPEND_BACKOFF_BASE_S * 2**retry))
        if retry == SPEND_RETRIES or _monotonic() + delay_s + SPEND_ATTEMPT_S > deadline:
            raise error
        _sleep(delay_s)


def reserve(buyer_id: str, amount: str, limit: Decimal, day: str) -> str | None:
    """Reserve `amount` against the limit for `day`. Returns an error code, or None when reserved.

    The amount > limit check runs first: without it, a buyer's first purchase of
    the day would pass the `attribute_not_exists(spent)` branch whatever its size.
    """
    if Decimal(amount) > limit:
        return "buyer_limit_exceeded"
    expires = int((_now() + dt.timedelta(days=2)).timestamp())
    try:
        _spend_update(
            TableName=os.environ["SPEND_TABLE"],
            Key=_spend_key(buyer_id, day),
            UpdateExpression="ADD spent :amount SET expiresAt = if_not_exists(expiresAt, :expires)",
            ConditionExpression="attribute_not_exists(spent) OR spent <= :limitMinusAmount",
            ExpressionAttributeValues={
                ":amount": {"N": amount},
                ":limitMinusAmount": {"N": f"{limit - Decimal(amount):.2f}"},
                ":expires": {"N": str(expires)},
            },
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return "buyer_limit_exceeded"
        return "limit_check_unavailable"
    except (BotoCoreError, KeyError):
        return "limit_check_unavailable"
    return None


def release(buyer_id: str, amount: str, day: str) -> bool:
    """Give a reservation back, against the day it was made on, when nothing reached Payments. Only an existing
    spend row is decremented: if TTL already removed it, there is nothing to give back, and no negative row is
    created. The row keeps an expiry."""
    expires = int((_now() + dt.timedelta(days=2)).timestamp())
    try:
        _spend_update(
            TableName=os.environ["SPEND_TABLE"],
            Key=_spend_key(buyer_id, day),
            UpdateExpression="ADD spent :minusAmount SET expiresAt = if_not_exists(expiresAt, :expires)",
            ConditionExpression="attribute_exists(spent)",
            ExpressionAttributeValues={":minusAmount": {"N": f"-{amount}"}, ":expires": {"N": str(expires)}},
        )
    except ClientError as e:
        return e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"
    except (BotoCoreError, KeyError):
        return False
    return True


def _create_with_retries(kwargs: dict, remaining_ms=None) -> tuple[str, dict | None, Exception | None, int]:
    """("ok" | "final" | "unknown", response, error, attempts). Retries RETRYABLE_HTTP with the same clientToken.

    `remaining_ms` is the Lambda context's get_remaining_time_in_millis, or None. The first attempt always runs.
    A retry runs only if its delay, one more attempt and the follow-up write still fit in the remaining time;
    otherwise the outcome is unknown, so the cart keeps its token for a retried checkout.
    """
    attempts = 0
    while True:
        attempts += 1
        try:
            return "ok", payments_client().create_payment_intent(**kwargs), None, attempts
        except ClientError as e:
            status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status not in RETRYABLE_HTTP:
                return "final", None, e, attempts
            if attempts > len(RETRY_DELAYS_S):
                return "unknown", None, e, attempts
            delay_s = RETRY_DELAYS_S[attempts - 1]
            if remaining_ms is not None and remaining_ms() < delay_s * 1000 + ATTEMPT_BUDGET_MS + FINISH_BUDGET_MS:
                return "unknown", None, e, attempts
            _sleep(delay_s)
        except ParamValidationError as e:  # refused by botocore before sending: nothing reached Payments
            return "final", None, e, attempts
        except BotoCoreError as e:  # timeout or connection error: the outcome is unknown
            return "unknown", None, e, attempts


# ---------- the server-held cart ----------


class CartError(Exception):
    """A cart write lost a race or DynamoDB failed; `code` is the tool error code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def item_caps() -> dict:
    """ITEM_QUANTITY_CAPS as {sku: cap}. Malformed or missing means no item is allowed (fail closed)."""
    try:
        caps = json.loads(os.environ.get("ITEM_QUANTITY_CAPS") or "{}")
    except ValueError:
        return {}
    if not isinstance(caps, dict):
        return {}
    return {k: v for k, v in caps.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)}


def _ids(event: dict, allowed: frozenset) -> tuple[str, str]:
    extra = sorted(set(event) - allowed)
    if extra:
        raise InputError("invalid_input", f"unexpected arguments: {', '.join(extra)}")
    buyer_id, session_id = event.get("buyer_id"), event.get("session_id")
    if not isinstance(buyer_id, str) or not BUYER_ID_RE.fullmatch(buyer_id):
        raise InputError("invalid_input", "buyer_id must match ^[A-Za-z0-9_-]{1,64}$")
    if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
        raise InputError("invalid_input", "session_id must match ^[A-Za-z0-9_-]{1,100}$")
    return buyer_id, session_id


def _cart_key(buyer_id: str, session_id: str) -> dict:
    return {"pk": {"S": f"{buyer_id}#{session_id}"}}


def _load_cart(buyer_id: str, session_id: str) -> dict | None:
    """The cart item as plain values, or None. Consistent read, so a checkout sees the last add."""
    try:
        item = (
            dynamodb_client()
            .get_item(TableName=os.environ["CART_TABLE"], Key=_cart_key(buyer_id, session_id), ConsistentRead=True)
            .get("Item")
        )
    except (ClientError, BotoCoreError, KeyError):
        raise CartError("cart_unavailable", "the cart could not be read; nothing was changed") from None
    if not item:
        return None
    try:
        return _cart_from_item(item)
    except (KeyError, ValueError, TypeError, AttributeError):
        # A cart row without the attributes this code writes (a partial or foreign write) fails closed.
        raise CartError("cart_unavailable", "the cart could not be read; nothing was changed") from None


def _cart_from_item(item: dict) -> dict:
    return {
        "cartId": item["cartId"]["S"],
        "status": item["status"]["S"],
        "version": int(item["version"]["N"]),
        "expiresAt": int(item["expiresAt"]["N"]) if "expiresAt" in item else None,  # absent while CHECKING_OUT
        "lines": {sku: int(q["N"]) for sku, q in (item.get("lines", {}).get("M") or {}).items()},
        "clientToken": (item.get("clientToken") or {}).get("S"),
        "amount": (item.get("amount") or {}).get("S"),
        "reserved": (item.get("reserved") or {}).get("BOOL", False),
        "reservedDay": (item.get("reservedDay") or {}).get("S"),
        "lockedAt": int(item["lockedAt"]["N"]) if "lockedAt" in item else None,
        "pricedLines": _stored_lines((item.get("pricedLines") or {}).get("S")),
    }


STORED_PRICE_RE = re.compile(r"[0-9]{1,7}\.[0-9]{2}")


def _stored_lines(text: str | None) -> list[dict] | None:
    """The lines and unit prices a locked cart's checkout sent, or None (not locked, or locked before they were
    stored)."""
    if not text:
        return None
    try:
        out = [
            {"sku": str(ln["sku"]), "quantity": int(ln["quantity"]), "unitPrice": str(ln["unitPrice"])}
            for ln in json.loads(text)
        ]
    except (ValueError, TypeError, KeyError):
        return None
    if not out or not all(STORED_PRICE_RE.fullmatch(ln["unitPrice"]) and ln["quantity"] > 0 for ln in out):
        return None
    return out


def _lock_expired(cart: dict) -> bool:
    """True for a CHECKING_OUT cart locked LOCK_MAX_AGE_S or longer. Carts locked before lockedAt existed never
    expire on their own."""
    return (
        cart["status"] == CHECKING_OUT
        and cart["lockedAt"] is not None
        and int(_now().timestamp()) - cart["lockedAt"] >= LOCK_MAX_AGE_S
    )


def _reopen(buyer_id: str, session_id: str, cart_id: str, token: str | None) -> bool:
    """CHECKING_OUT -> OPEN, only while the cart is still locked with this token. Returns False if the write failed
    or the cart changed, so the caller doesn't release the reservation."""
    condition = "#c = :cid AND #s = :checking"
    values = {
        ":cid": {"S": cart_id},
        ":checking": {"S": CHECKING_OUT},
        ":open": {"S": OPEN},
        ":exp": {"N": str(int(_now().timestamp()) + CART_TTL_S)},
        ":one": {"N": "1"},
    }
    if token:
        condition += " AND #t = :token"
        values[":token"] = {"S": token}
    try:
        dynamodb_client().update_item(
            TableName=os.environ["CART_TABLE"],
            Key=_cart_key(buyer_id, session_id),
            UpdateExpression="SET #s = :open, #e = :exp, #v = #v + :one REMOVE #t, #a, #r, #d, #la, #pl",
            ConditionExpression=condition,
            ExpressionAttributeNames={
                "#c": "cartId",
                "#s": "status",
                "#e": "expiresAt",
                "#v": "version",
                "#t": "clientToken",
                "#a": "amount",
                "#r": "reserved",
                "#d": "reservedDay",
                "#la": "lockedAt",
                "#pl": "pricedLines",
            },
            ExpressionAttributeValues=values,
        )
    except (ClientError, BotoCoreError, KeyError):
        return False
    return True


def _settle_lock(buyer_id: str, session_id: str, cart: dict) -> tuple[bool, str]:
    """Reopen a cart whose lock expired. Its reservation stays counted on its day: the first attempt may have
    created an intent, and there is no lookup by clientToken to tell. Returns (reopened, reservation)."""
    reopened = _reopen(buyer_id, session_id, cart["cartId"], cart["clientToken"])
    return reopened, "reservation_kept" if cart["reserved"] else "none"


def _write(call) -> None:
    try:
        call()
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise CartError("cart_busy", "the cart changed during this call; retry once") from None
        raise CartError("cart_unavailable", "the cart could not be updated; nothing was changed") from None
    except (BotoCoreError, KeyError):
        raise CartError("cart_unavailable", "the cart could not be updated; nothing was changed") from None


def _new_cart_id() -> str:
    return "cart-" + secrets.token_hex(10)


def _put_new_cart(buyer_id: str, session_id: str, sku: str, quantity: int, now: int) -> dict:
    """A new cart, only when none exists, the last one was checked out, or it expired. A CHECKING_OUT cart is
    never replaced, even when expired: it holds the clientToken of a checkout whose outcome is unknown."""
    cart_id = _new_cart_id()
    expires = now + CART_TTL_S
    _write(
        lambda: dynamodb_client().put_item(
            TableName=os.environ["CART_TABLE"],
            Item={
                **_cart_key(buyer_id, session_id),
                "cartId": {"S": cart_id},
                "status": {"S": OPEN},
                "version": {"N": "1"},
                "lines": {"M": {sku: {"N": str(quantity)}}},
                "createdAt": {"N": str(now)},
                "expiresAt": {"N": str(expires)},
            },
            ConditionExpression="attribute_not_exists(pk) OR #s = :done OR (#e < :now AND #s <> :checking)",
            ExpressionAttributeNames={"#s": "status", "#e": "expiresAt"},
            ExpressionAttributeValues={
                ":done": {"S": CHECKED_OUT},
                ":now": {"N": str(now)},
                ":checking": {"S": CHECKING_OUT},
            },
        )
    )
    return {"cartId": cart_id, "lines": {sku: quantity}}


def _add_to_open_cart(buyer_id: str, session_id: str, cart: dict, sku: str, quantity: int, now: int) -> dict:
    _write(
        lambda: dynamodb_client().update_item(
            TableName=os.environ["CART_TABLE"],
            Key=_cart_key(buyer_id, session_id),
            UpdateExpression="SET #l.#k = :q, #v = #v + :one, #e = :exp",
            ConditionExpression="#s = :open AND #v = :v",
            ExpressionAttributeNames={"#l": "lines", "#k": sku, "#v": "version", "#e": "expiresAt", "#s": "status"},
            ExpressionAttributeValues={
                ":q": {"N": str(quantity)},
                ":one": {"N": "1"},
                ":exp": {"N": str(now + CART_TTL_S)},
                ":open": {"S": OPEN},
                ":v": {"N": str(cart["version"])},
            },
        )
    )
    return {"cartId": cart["cartId"], "lines": {**cart["lines"], sku: quantity}}


def priced_lines(lines: dict, *, checks: bool = True) -> tuple[list[dict], int]:
    """Lines sorted by SKU with catalog unit prices, and the total in cents (unit price x quantity, summed).
    Raises InputError for an item that left the catalog, is out of stock, or breaks its cap. With checks=False
    (the retry of a checkout locked before its lines were stored) only the price is looked up: stock and caps
    were checked when the cart was locked."""
    caps = item_caps()
    out, total = [], 0
    for sku in sorted(lines):
        quantity = lines[sku]
        item = CATALOG.get(sku)
        if item is None:
            raise InputError("unknown_item", f"{sku} is not in the catalog")
        if checks:
            if not item["inStock"]:
                raise InputError("out_of_stock", f"{sku} is out of stock")
            if sku not in caps:
                raise InputError("item_not_allowed", f"{sku} cannot be bought through the assistant")
            if quantity > caps[sku]:
                raise InputError("quantity_limit", f"at most {caps[sku]} of {sku} per cart")
        total += cents(item["priceUsd"]) * quantity
        out.append({"sku": sku, "name": item["name"], "quantity": quantity, "unitPrice": item["priceUsd"]})
    return out, total


def _cart_view(cart_id: str, lines: list[dict], total_cents: int) -> dict:
    return {"cartId": cart_id, "lines": lines, "cartTotal": usd(total_cents), "currency": "USD"}


def _log_lines(lines: list[dict]) -> list[dict]:
    return [{"sku": ln["sku"], "quantity": ln["quantity"], "unitPrice": ln["unitPrice"]} for ln in lines]


def add_to_cart(event: dict, base: dict) -> dict:
    line = {
        **base,
        "buyerId": event.get("buyer_id"),
        "sessionId": event.get("session_id"),
        "sku": event.get("item_id"),
        "quantity": event.get("quantity"),
    }
    try:
        buyer_id, session_id = _ids(event, ADD_ARGS)
        sku, quantity = event.get("item_id"), event.get("quantity")
        if not isinstance(sku, str) or not SKU_RE.fullmatch(sku):
            raise InputError("invalid_input", "item_id must match ^[A-Z0-9-]{3,32}$")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise InputError("invalid_input", "quantity must be a whole number of at least 1")
        item = CATALOG.get(sku)
        if item is None:
            raise InputError("unknown_item", f"{sku} is not in the catalog")
        if not item["inStock"]:
            raise InputError("out_of_stock", f"{sku} is out of stock")
        caps = item_caps()
        if sku not in caps:
            raise InputError("item_not_allowed", f"{sku} cannot be bought through the assistant")
        now = int(_now().timestamp())
        cart = _load_cart(buyer_id, session_id)
        if cart is not None and _lock_expired(cart):
            reopened, reservation = _settle_lock(buyer_id, session_id, cart)
            _log(
                logging.WARNING,
                {
                    **line,
                    "event": "lock_expired",
                    "cartId": cart["cartId"],
                    "cartReopened": reopened,
                    "reservation": reservation,
                },
            )
            if not reopened:
                raise CartError("cart_unavailable", "the cart could not be updated; nothing was changed")
            cart = {**cart, "status": OPEN, "expiresAt": now + CART_TTL_S, "version": cart["version"] + 1}
        # A CHECKING_OUT cart is never fresh, even when expired: its checkout outcome is unknown.
        fresh = (
            cart is None
            or cart["status"] == CHECKED_OUT
            or (cart["status"] == OPEN and cart["expiresAt"] is not None and cart["expiresAt"] < now)
        )
        if not fresh and cart["status"] != OPEN:
            raise CartError(
                "cart_busy",
                "a checkout of this cart has not finished; call checkout again with the "
                "same cart_id and expected_total",
            )
        new_quantity = quantity + (0 if fresh else cart["lines"].get(sku, 0))
        if new_quantity > caps[sku]:
            raise InputError("quantity_limit", f"at most {caps[sku]} of {sku} per cart")
        # Price the resulting cart before writing it, so a line that can no longer be priced (out of stock, or
        # no longer allowed) refuses the add instead of following a committed write.
        lines, total = priced_lines({sku: new_quantity} if fresh else {**cart["lines"], sku: new_quantity})
        if fresh:
            updated = _put_new_cart(buyer_id, session_id, sku, new_quantity, now)
        else:
            updated = _add_to_open_cart(buyer_id, session_id, cart, sku, new_quantity, now)
    except (InputError, CartError) as e:
        level = logging.ERROR if e.code == "cart_unavailable" else logging.INFO
        _log(level, {**line, "event": "input_rejected" if isinstance(e, InputError) else e.code, "code": e.code})
        return _error(e.code, str(e))
    _log(
        logging.INFO,
        {
            **line,
            "event": "cart_updated",
            "cartId": updated["cartId"],
            "lines": _log_lines(lines),
            "cartTotal": usd(total),
            "newCart": fresh,
        },
    )
    return _cart_view(updated["cartId"], lines, total)


def _mark_checked_out(buyer_id: str, session_id: str, cart_id: str, token: str, intent_id: str) -> tuple[str, dict]:
    """CHECKING_OUT -> CHECKED_OUT, only while the cart is still locked with this token. Returns (result, old item):
    "saved"; "already_saved" (another call with the same token already checked the cart out); "reopened" (this
    cart was reopened while the call was in flight); "replaced" (a different cart now holds the key); "unknown"
    (the condition failed but no old item came back); or "failed". A failed condition returns the old item."""
    try:
        dynamodb_client().update_item(
            TableName=os.environ["CART_TABLE"],
            Key=_cart_key(buyer_id, session_id),
            UpdateExpression="SET #s = :done, #p = :pi, #e = :exp",
            ConditionExpression="#c = :cid AND #s = :checking AND #t = :token",
            ExpressionAttributeNames={
                "#c": "cartId",
                "#s": "status",
                "#p": "paymentIntentId",
                "#e": "expiresAt",
                "#t": "clientToken",
            },
            ExpressionAttributeValues={
                ":cid": {"S": cart_id},
                ":checking": {"S": CHECKING_OUT},
                ":token": {"S": token},
                ":done": {"S": CHECKED_OUT},
                ":pi": {"S": intent_id},
                ":exp": {"N": str(int(_now().timestamp()) + CART_TTL_S)},
            },
            ReturnValuesOnConditionCheckFailure="ALL_OLD",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            return "failed", {}
        old = e.response.get("Item") or {}
        if not old:
            return "unknown", {}
        if (old.get("cartId") or {}).get("S") != cart_id:
            return "replaced", old
        status = (old.get("status") or {}).get("S")
        if status == CHECKED_OUT and (old.get("clientToken") or {}).get("S") == token:
            return "already_saved", old
        return "reopened", old
    except (BotoCoreError, KeyError):
        return "failed", {}
    return "saved", {}


def _start_checkout(
    buyer_id: str, session_id: str, cart: dict, token: str, amount: str, reserved: bool, day: str, lines: list[dict]
) -> None:
    """OPEN -> CHECKING_OUT, storing the clientToken, the amount, the priced lines, the reservation and its day
    before CreatePaymentIntent. A retry replays the stored lines and prices, so a catalog change while the
    outcome is unknown can't refuse the retry that settles it. Also removes expiresAt, so DynamoDB TTL can't
    delete the cart and its token while the outcome is unknown, and records lockedAt for LOCK_MAX_AGE_S.
    Checking out or reopening the cart sets expiresAt again."""
    priced = json.dumps(_log_lines(lines), separators=(",", ":"))
    _write(
        lambda: dynamodb_client().update_item(
            TableName=os.environ["CART_TABLE"],
            Key=_cart_key(buyer_id, session_id),
            UpdateExpression=(
                "SET #s = :checking, #t = :token, #a = :amount, #r = :reserved, #d = :day, "
                "#la = :lockedAt, #pl = :priced, #v = #v + :one REMOVE #e"
            ),
            ConditionExpression="#s = :open AND #v = :v AND #c = :cid",
            ExpressionAttributeNames={
                "#s": "status",
                "#t": "clientToken",
                "#a": "amount",
                "#r": "reserved",
                "#d": "reservedDay",
                "#la": "lockedAt",
                "#e": "expiresAt",
                "#v": "version",
                "#c": "cartId",
                "#pl": "pricedLines",
            },
            ExpressionAttributeValues={
                ":checking": {"S": CHECKING_OUT},
                ":token": {"S": token},
                ":amount": {"S": amount},
                ":priced": {"S": priced},
                ":reserved": {"BOOL": reserved},
                ":day": {"S": day},
                ":lockedAt": {"N": str(int(_now().timestamp()))},
                ":one": {"N": "1"},
                ":open": {"S": OPEN},
                ":v": {"N": str(cart["version"])},
                ":cid": {"S": cart["cartId"]},
            },
        )
    )


def _refused(line: dict, code: str, message: str) -> dict:
    level = logging.ERROR if code in ("cart_unavailable", "limit_check_unavailable") else logging.INFO
    _log(
        level,
        {
            **line,
            "event": code
            if code
            in ("buyer_limit_exceeded", "limit_check_unavailable", "total_mismatch", "cart_unavailable", "cart_busy")
            else "input_rejected",
            "code": code,
        },
    )
    return _error(code, message)


def checkout(event: dict, base: dict, remaining_ms=None) -> dict:
    """`remaining_ms` is the Lambda context's get_remaining_time_in_millis (None outside Lambda)."""
    line = {
        **base,
        "buyerId": event.get("buyer_id"),
        "sessionId": event.get("session_id"),
        "cartId": event.get("cart_id"),
        "currency": "USD",
    }
    try:
        buyer_id, session_id = _ids(event, CHECKOUT_ARGS)
        cart_id = event.get("cart_id")
        if not isinstance(cart_id, str) or not CART_ID_RE.fullmatch(cart_id):
            raise InputError("invalid_input", "cart_id must be the cartId from add_to_cart")
        expected = amount_string(event.get("expected_total"))
        line["expectedTotal"] = expected
        cart = _load_cart(buyer_id, session_id)
        if cart is None or cart["cartId"] != cart_id:
            # Another buyer's or session's cart is never read: the key is this buyer's and session's.
            raise InputError("cart_not_found", "no open cart with that cart_id for this shopper")
        if cart["status"] == CHECKED_OUT:
            raise InputError("cart_checked_out", "this cart was already checked out; start a new cart")
        if _lock_expired(cart):
            reopened, reservation = _settle_lock(buyer_id, session_id, cart)
            _log(
                logging.WARNING, {**line, "event": "lock_expired", "cartReopened": reopened, "reservation": reservation}
            )
            if not reopened:
                return _error("cart_unavailable", "the cart could not be updated; nothing was changed")
            return _error(
                "cart_reopened",
                "an earlier checkout of this cart had an unknown outcome for more than 24 "
                "hours, so the cart was reopened and no new payment was started; call "
                "checkout again to start a new payment",
            )
        retry = cart["status"] == CHECKING_OUT
        # A CHECKING_OUT cart skips the expiry check: its earlier checkout's outcome is unknown, and only a
        # retry with the stored clientToken can settle it.
        if not retry and cart["expiresAt"] is not None and cart["expiresAt"] < int(_now().timestamp()):
            raise InputError("cart_expired", "this cart expired; start a new cart")
        if not cart["lines"]:
            raise InputError("cart_empty", "the cart is empty")
        if retry and cart["pricedLines"]:
            # Replay what the unfinished checkout sent, not today's catalog: a price, stock or cap change since
            # then must not refuse the retry that settles it.
            lines = cart["pricedLines"]
            total_cents = sum(cents(ln["unitPrice"]) * ln["quantity"] for ln in lines)
        else:
            # A retry of a cart locked before its lines were stored skips the stock and cap checks it already
            # passed. Only a price change or a removed item can still refuse it; the 24-hour lock age bounds that.
            lines, total_cents = priced_lines(cart["lines"], checks=not retry)
    except (InputError, CartError) as e:
        return _refused(line, e.code, str(e))
    total = usd(total_cents)
    line.update(amount=total, lineItems=_log_lines(lines))
    if Decimal(expected) != Decimal(total):
        return _refused(
            line,
            "total_mismatch",
            f"expected_total {expected} does not match the cart total {total} USD; nothing was charged",
        )

    if retry:
        # The last checkout's outcome is unknown: reuse its token so Payments cannot create a second intent.
        if cart["amount"] != total or not cart["clientToken"]:
            return _refused(line, "total_mismatch", "the cart total changed during an unfinished checkout")
        client_token, reserved = cart["clientToken"], bool(cart["reserved"])
        day = cart["reservedDay"] or _today()  # carts locked before reservedDay existed fall back to today
        if reserved:
            line["reservedDay"] = day
    else:
        day = _today()  # computed once: a release after midnight still goes against the reservation's day
        limit_raw = os.environ.get("LIMIT_PER_BUYER_DAILY_USD", "")
        reserved = False
        if limit_raw:
            code = reserve(buyer_id, total, Decimal(limit_raw), day)
            if code:
                message = (
                    "this buyer's daily limit would be exceeded"
                    if code == "buyer_limit_exceeded"
                    else "the daily limit could not be checked; no payment was started"
                )
                return _refused(line, code, message)
            reserved = True
        client_token = str(uuid.uuid4())
        try:
            _start_checkout(buyer_id, session_id, cart, client_token, total, reserved, day, lines)
        except CartError as e:
            # A timeout or server error on the lock write doesn't prove it didn't apply (and a botocore retry of
            # an applied write fails its condition). Re-read the cart: if it is locked with this token, keep the
            # reservation, because the next checkout replays this token without reserving again. Release only
            # when the lock definitely isn't there; if the cart can't be read, keep it (fail closed).
            try:
                now_cart = _load_cart(buyer_id, session_id)
                locked = bool(
                    now_cart and now_cart["status"] == CHECKING_OUT and now_cart["clientToken"] == client_token
                )
            except CartError:
                now_cart, locked = None, True
            if reserved and locked:
                reservation = "reservation_kept"
            elif reserved:
                reservation = "reservation_released" if release(buyer_id, total, day) else "reservation_release_failed"
            else:
                reservation = "none"
            line.update(reservation=reservation, cartLocked=locked)
            if locked:
                return _refused(
                    line,
                    e.code,
                    "the cart may already be locked for this checkout; call checkout "
                    "again with the same cart_id and expected_total",
                )
            return _refused(line, e.code, str(e))

    amount = {"value": total, "currency": "USD"}
    kwargs = {
        "userId": buyer_id,
        "agentName": os.environ.get("AGENT_NAME", ""),
        "paymentManagerArn": os.environ.get("PAYMENT_MANAGER_ARN", ""),
        "paymentConnectorId": os.environ.get("PAYMENT_CONNECTOR_ID", ""),
        "captureStrategy": "INSTANT",
        "checkoutDetails": {
            "totalAmount": amount,
            "merchant": {"name": os.environ.get("MERCHANT_NAME", "")},
            # `amount` is the unit price; the service checks that the sum of amount x quantity equals totalAmount.
            "lineItems": [
                {"sku": ln["sku"], "quantity": ln["quantity"], "amount": {"value": ln["unitPrice"], "currency": "USD"}}
                for ln in lines
            ],
        },
        "clientToken": client_token,
    }
    line.update(clientToken=client_token, retry=retry)
    outcome, response, err, attempts = _create_with_retries(kwargs, remaining_ms)
    line["attempts"] = attempts

    if outcome == "ok":
        intent = response["paymentIntent"]
        saved, _ = _mark_checked_out(buyer_id, session_id, cart_id, client_token, intent["paymentIntentId"])
        extra, reservation, cart_saved = {}, "reserved" if reserved else "none", saved in ("saved", "already_saved")
        if saved == "already_saved":
            extra = {"alreadySaved": True}
        elif saved in ("reopened", "replaced", "unknown", "failed"):
            # This intent exists but the cart wasn't marked with it: an overlapping call on the session changed
            # the cart, or the cart write failed (the cart then stays locked until a retry or the 24-hour reopen).
            # Its amount is still counted: a sent request's reservation is never released.
            extra = {
                "reopened": {"intentAfterReopen": True},
                "replaced": {"cartReplaced": True},
                "unknown": {"cartStateUnknown": True},
                "failed": {"cartWriteFailed": True},
            }[saved]
        _log(
            logging.WARNING if saved in ("reopened", "replaced", "unknown", "failed") else logging.INFO,
            {
                **line,
                "event": "payment_intent_created",
                "paymentIntentId": intent["paymentIntentId"],
                "status": intent["status"],
                "paymentsRequestId": _request_id(response),
                "reservation": reservation,
                "cartSaved": cart_saved,
                **extra,
            },
        )
        return {
            "paymentIntentId": intent["paymentIntentId"],
            "status": intent["status"],
            "buyerApprovalStatus": intent["buyerApprovalStatus"],
            "amount": amount,
            "cartId": cart_id,
        }

    if isinstance(err, ClientError):
        code = err.response.get("Error", {}).get("Code", "PaymentsError")
        message = redact_text(str(err.response.get("Error", {}).get("Message", "")))[:300]
        request_id = _request_id(err.response)
    elif isinstance(err, ParamValidationError):
        code, message, request_id = "invalid_request", redact_text(str(err))[:300], None
    else:
        code, message, request_id = "payments_unavailable", type(err).__name__, None
    after_unknown = retry or attempts > 1  # an earlier attempt with this token has an unknown outcome
    if outcome == "unknown" or after_unknown:
        # The outcome is unknown, or a final error came after an unknown one. A replay sends the stored lines but
        # the current config (connector, merchant and agent names), so even a ValidationException doesn't prove
        # the earlier attempt created nothing.
        # Keep the cart locked with its token and its reservation, start no new payment, and tell the agent how
        # to settle it. The 24-hour lock age bounds this. Only RETRYABLE_HTTP loops, so attempts > 1 means an
        # earlier unknown outcome.
        reservation = "reservation_kept" if reserved else "none"
        if reserved:
            line["reservedDay"] = day
        _log(
            logging.ERROR,
            {
                **line,
                "event": "payment_intent_failed",
                "code": code,
                "paymentsRequestId": request_id,
                "reservation": reservation,
                "outcomeUnknown": True,
            },
        )
        detail = f" ({message})" if message else ""
        return _error(
            code,
            "this checkout has an unknown outcome, so the cart stays locked and no new payment was "
            "started; call checkout once more with the same cart_id and expected_total to settle "
            f"it{detail}",
        )
    # A final error on the first attempt, or a request refused locally: reopen the cart. The reservation stays
    # counted once the request was sent; it is released only when nothing reached Payments, and only after the
    # reopen worked.
    reopened = _reopen(buyer_id, session_id, cart_id, client_token)
    sent = not isinstance(err, ParamValidationError)
    if not reserved:
        reservation = "none"
    elif not reopened or sent:
        reservation = "reservation_kept"
    else:
        reservation = "reservation_released" if release(buyer_id, total, day) else "reservation_release_failed"
    _log(
        logging.ERROR,
        {
            **line,
            "event": "payment_intent_failed",
            "code": code,
            "paymentsRequestId": request_id,
            "reservation": reservation,
            "cartReopened": reopened,
        },
    )
    return _error(code, message)


def lambda_handler(event, context):
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    tool = str(custom.get("bedrockAgentCoreToolName", ""))
    name = tool.rpartition("___")[2] if "___" in tool else ""
    base = {
        "tool": name or tool,
        "lambdaRequestId": getattr(context, "aws_request_id", None),
        "gateway": _gateway_context(custom),
    }
    if not isinstance(event, dict):
        _log(logging.INFO, {**base, "event": "input_rejected", "code": "invalid_input"})
        return _error("invalid_input", "the tool input must be a JSON object")
    if name == "search_catalog":
        return search_catalog(event, base)
    if name == "add_to_cart":
        return add_to_cart(event, base)
    if name == "checkout":
        return checkout(event, base, getattr(context, "get_remaining_time_in_millis", None))
    _log(logging.INFO, {**base, "event": "input_rejected", "code": "invalid_input"})
    return _error("invalid_input", "unknown tool")
