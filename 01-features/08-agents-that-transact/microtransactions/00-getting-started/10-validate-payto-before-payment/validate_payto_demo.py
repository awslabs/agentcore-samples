"""Offline-safe demo of pre-ProcessPayment ``payTo`` validation.

Runs four scenarios without touching AWS or moving real funds:
1. Known merchant with its pinned ``payTo`` address -> ALLOWED
2. Known merchant whose ``payTo`` suddenly changed -> BLOCKED + drift alarm
3. Zero/burn address -> BLOCKED
4. Unknown merchant verified through a stub x402 directory -> ALLOWED

Usage:
    python validate_payto_demo.py
"""

from __future__ import annotations

from payto_validator import (
    GuardedPaymentExecutor,
    MerchantAllowlistStore,
    PayToValidationError,
    PayToValidator,
)


def main() -> None:
    alarms: list[str] = []

    def on_drift(host: str, expected: frozenset[str], actual: str) -> None:
        msg = f"ALARM: payTo changed for {host}: expected={sorted(expected)} actual={actual}"
        alarms.append(msg)
        print(f"  [!] {msg}")

    def stub_x402_directory(host: str, pay_to: str) -> bool:
        directory = {
            "new-api.example.com": {"0x2222222222222222222222222222222222222222"},
        }
        return pay_to in directory.get(host, set())

    def simulated_process_payment(*, merchant_host: str, pay_to: str, amount_usd: str) -> dict:
        return {"status": "SIMULATED_OK", "merchant": merchant_host, "payTo": pay_to, "amountUsd": amount_usd}

    store = MerchantAllowlistStore(
        allowlist={"api.merchant.example": ["0x1111111111111111111111111111111111111111"]},
        on_address_drift=on_drift,
    )
    executor = GuardedPaymentExecutor(
        validator=PayToValidator(store, directory_lookup=stub_x402_directory),
        process_payment=simulated_process_payment,
    )

    scenarios = [
        ("Allowlisted merchant", "api.merchant.example", "0x1111111111111111111111111111111111111111"),
        ("Merchant payTo drift", "api.merchant.example", "0x9999999999999999999999999999999999999999"),
        ("Zero/burn address", "api.merchant.example", "0x0000000000000000000000000000000000000000"),
        ("Unknown merchant in directory", "new-api.example.com", "0x2222222222222222222222222222222222222222"),
    ]

    for label, host, pay_to in scenarios:
        print(f"=== {label} ===")
        try:
            receipt = executor.pay(merchant_host=host, pay_to=pay_to, amount_usd="0.01")
            print(f"  ALLOWED -> {receipt}")
        except PayToValidationError as exc:
            print(f"  BLOCKED -> {exc.result.reason}")

    print(f"\nTotal drift alarms fired: {len(alarms)}")


if __name__ == "__main__":
    main()
