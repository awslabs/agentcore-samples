"""Pre-ProcessPayment ``payTo`` address validator for x402 / AgentCore Payments.

AgentCore Payments does not enforce ``payTo`` restrictions server-side, so the
calling application must validate the recipient address before invoking
``ProcessPayment``. This module provides a pure-stdlib, fail-closed validator:

1. Rejects malformed addresses, zero/burn addresses, and explicit denylist entries.
2. Checks the merchant's pinned allowlist first; if a known merchant suddenly
   presents a different ``payTo`` address, fires an alarm callback and rejects.
3. For an unknown merchant, consults an optional x402 directory lookup callable;
   if unconfigured, unreachable, or unlisted, fails closed.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

# Well-known unrecoverable / burn addresses that must never receive funds.
BLOCKED_BURN_ADDRESSES = frozenset(
    {
        "0x0000000000000000000000000000000000000000",
        "0x000000000000000000000000000000000000dead",
    }
)


def normalize_merchant_host(host: str) -> str:
    """Normalize a merchant hostname or HTTP(S) URL for case-insensitive allowlist lookups."""
    raw = (host or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 0x20 for ch in raw):
        raise ValueError("merchant_host must be non-empty and contain no whitespace or control characters")

    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.scheme.lower() not in ("http", "https"):
            raise ValueError(f"Unsupported merchant_host scheme: {parsed.scheme!r}")
        if parsed.username or parsed.password:
            raise ValueError("merchant_host URL must not contain embedded credentials")
        hostname = parsed.hostname
        if not hostname:
            raise ValueError("merchant_host URL must contain a hostname")
        cleaned = hostname.lower().rstrip(".")
    else:
        if any(ch in raw for ch in ("/", "?", "#", "@", ":")):
            raise ValueError(f"Invalid bare merchant_host: {host!r}")
        cleaned = raw.lower().rstrip(".")

    if not cleaned:
        raise ValueError("merchant_host must be non-empty")
    if len(cleaned) > 253:
        raise ValueError("merchant_host exceeds maximum length of 253 characters")
    labels = cleaned.split(".")
    if any(not label or len(label) > 63 for label in labels):
        raise ValueError(f"Invalid DNS label in merchant_host: {host!r}")
    return cleaned


def normalize_evm_address(address: str) -> str:
    """Validate and lowercase an EVM address (``0x`` + 40 hex characters)."""
    cleaned = (address or "").strip()
    if not EVM_ADDRESS_RE.match(cleaned):
        raise ValueError(f"Invalid EVM address format: {address!r}")
    return cleaned.lower()


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of a pre-``ProcessPayment`` ``payTo`` check."""

    allowed: bool
    reason: str
    merchant_host: str
    pay_to: str
    source: str
    drift_detected: bool = False


class PayToValidationError(RuntimeError):
    """Raised by :class:`GuardedPaymentExecutor` when a ``payTo`` check rejects."""

    def __init__(self, result: ValidationResult) -> None:
        super().__init__(f"Blocked payment to {result.merchant_host} ({result.pay_to}): {result.reason}")
        self.result = result


DriftCallback = Callable[[str, frozenset[str], str], None]
DirectoryLookup = Callable[[str, str], bool]


class MerchantAllowlistStore:
    """In-memory merchant -> expected ``payTo`` mapping with denylist and drift alarms."""

    def __init__(
        self,
        allowlist: Mapping[str, Iterable[str]] | None = None,
        denylist: Iterable[str] | None = None,
        on_address_drift: DriftCallback | None = None,
    ) -> None:
        self._allowlist: dict[str, frozenset[str]] = {}
        for host, addresses in (allowlist or {}).items():
            normalized_host = normalize_merchant_host(host)
            normalized_addrs = frozenset(normalize_evm_address(addr) for addr in addresses)
            if not normalized_addrs:
                raise ValueError(f"Allowlist entry for {normalized_host!r} cannot be empty")
            self._allowlist[normalized_host] = normalized_addrs

        self._denylist: frozenset[str] = frozenset(normalize_evm_address(addr) for addr in (denylist or ()))
        self._on_address_drift = on_address_drift

    @classmethod
    def from_json_file(
        cls,
        path: str | Path,
        *,
        on_address_drift: DriftCallback | None = None,
    ) -> MerchantAllowlistStore:
        """Load allowlist and optional denylist configuration from a JSON file."""
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise TypeError("Allowlist config JSON must be an object")
        allowlist = raw.get("allowlist")
        if not isinstance(allowlist, Mapping):
            raise TypeError("Allowlist config JSON must contain an 'allowlist' object")
        denylist = raw.get("denylist", ())
        return cls(allowlist=allowlist, denylist=denylist, on_address_drift=on_address_drift)

    def is_blocked(self, normalized_pay_to: str) -> str | None:
        if normalized_pay_to in BLOCKED_BURN_ADDRESSES:
            return "burn_or_zero_address"
        if normalized_pay_to in self._denylist:
            return "denylisted_address"
        return None

    def expected_for(self, normalized_host: str) -> frozenset[str] | None:
        return self._allowlist.get(normalized_host)

    def notify_drift(self, normalized_host: str, expected: frozenset[str], actual: str) -> None:
        if self._on_address_drift is not None:
            try:
                self._on_address_drift(normalized_host, expected, actual)
            except Exception:
                logger.exception("on_address_drift callback failed for merchant %s", normalized_host)


class PayToValidator:
    """Validates x402 ``payTo`` addresses before ``ProcessPayment`` is invoked."""

    def __init__(
        self,
        store: MerchantAllowlistStore,
        directory_lookup: DirectoryLookup | None = None,
    ) -> None:
        self._store = store
        self._directory_lookup = directory_lookup

    def validate(self, merchant_host: str, pay_to: str) -> ValidationResult:
        try:
            host = normalize_merchant_host(merchant_host)
        except ValueError as exc:
            return ValidationResult(
                allowed=False,
                reason=str(exc),
                merchant_host=merchant_host,
                pay_to=pay_to,
                source="syntax",
            )

        try:
            addr = normalize_evm_address(pay_to)
        except ValueError as exc:
            return ValidationResult(
                allowed=False,
                reason=str(exc),
                merchant_host=host,
                pay_to=pay_to,
                source="syntax",
            )

        block_reason = self._store.is_blocked(addr)
        if block_reason:
            return ValidationResult(
                allowed=False,
                reason=block_reason,
                merchant_host=host,
                pay_to=addr,
                source="blocklist",
            )

        expected = self._store.expected_for(host)
        if expected is not None:
            if addr in expected:
                return ValidationResult(
                    allowed=True,
                    reason="matched_allowlist",
                    merchant_host=host,
                    pay_to=addr,
                    source="allowlist",
                )
            self._store.notify_drift(host, expected, addr)
            return ValidationResult(
                allowed=False,
                reason=f"payTo drift detected for known merchant {host}",
                merchant_host=host,
                pay_to=addr,
                source="allowlist",
                drift_detected=True,
            )

        # Unknown merchant: require explicit directory verification; otherwise fail closed.
        if self._directory_lookup is None:
            return ValidationResult(
                allowed=False,
                reason="unknown_merchant_no_directory_configured",
                merchant_host=host,
                pay_to=addr,
                source="fail_closed",
            )

        try:
            verified = bool(self._directory_lookup(host, addr))
        except Exception as exc:  # noqa: BLE001 - directory outage must fail closed
            return ValidationResult(
                allowed=False,
                reason=f"directory_lookup_error: {type(exc).__name__}",
                merchant_host=host,
                pay_to=addr,
                source="directory",
            )

        if verified:
            return ValidationResult(
                allowed=True,
                reason="verified_by_directory",
                merchant_host=host,
                pay_to=addr,
                source="directory",
            )
        return ValidationResult(
            allowed=False,
            reason="merchant_payto_not_in_directory",
            merchant_host=host,
            pay_to=addr,
            source="directory",
        )


class GuardedPaymentExecutor:
    """Wraps a ``ProcessPayment`` callable so rejected addresses never reach it."""

    def __init__(
        self,
        validator: PayToValidator,
        process_payment: Callable[..., Any],
        *,
        max_amount_usd: str | Decimal | None = None,
    ) -> None:
        self._validator = validator
        self._process_payment = process_payment
        self._max_amount_usd: Decimal | None = None
        if max_amount_usd is not None:
            parsed_max = _parse_positive_amount(max_amount_usd, field_name="max_amount_usd")
            self._max_amount_usd = parsed_max

    def pay(self, *, merchant_host: str, pay_to: str, amount_usd: str, **kwargs: Any) -> Any:
        result = self._validator.validate(merchant_host, pay_to)
        if not result.allowed:
            raise PayToValidationError(result)
        amount = _parse_positive_amount(amount_usd, field_name="amount_usd")
        if self._max_amount_usd is not None and amount > self._max_amount_usd:
            raise ValueError(
                f"amount_usd {format(amount, 'f')} exceeds configured max_amount_usd {format(self._max_amount_usd, 'f')}"
            )
        return self._process_payment(
            merchant_host=result.merchant_host,
            pay_to=result.pay_to,
            amount_usd=format(amount, "f"),
            **kwargs,
        )


def _parse_positive_amount(value: str | Decimal, *, field_name: str) -> Decimal:
    """Parse ``value`` as a positive, finite Decimal amount."""
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"Invalid {field_name}: {value!r}") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{field_name} must be a positive finite number, got {value!r}")
    return amount
