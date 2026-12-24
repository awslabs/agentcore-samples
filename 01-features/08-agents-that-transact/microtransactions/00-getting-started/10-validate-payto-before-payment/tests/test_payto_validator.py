"""Offline unit tests for pre-ProcessPayment ``payTo`` validation."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from payto_validator import (
    GuardedPaymentExecutor,
    MerchantAllowlistStore,
    PayToValidationError,
    PayToValidator,
)

GOOD_ADDR = "0x1111111111111111111111111111111111111111"
NEW_ADDR = "0x2222222222222222222222222222222222222222"
EVIL_ADDR = "0x9999999999999999999999999999999999999999"
ZERO_ADDR = "0x0000000000000000000000000000000000000000"
DEAD_ADDR = "0x000000000000000000000000000000000000dEaD"


class PayToValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.alarms: list[tuple[str, frozenset[str], str]] = []
        self.store = MerchantAllowlistStore(
            allowlist={"api.merchant.example": [GOOD_ADDR]},
            denylist=[EVIL_ADDR],
            on_address_drift=lambda host, exp, act: self.alarms.append((host, exp, act)),
        )
        self.process_payment = MagicMock(return_value={"status": "OK"})

    def test_allowlisted_merchant_and_address_passes(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        receipt = executor.pay(
            merchant_host="API.Merchant.Example.", pay_to=GOOD_ADDR.upper().replace("0X", "0x"), amount_usd="0.01"
        )
        self.assertEqual(receipt, {"status": "OK"})
        self.process_payment.assert_called_once()
        self.assertEqual(self.alarms, [])

    def test_known_merchant_address_drift_blocks_and_fires_alarm(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        with self.assertRaises(PayToValidationError) as caught:
            executor.pay(merchant_host="api.merchant.example", pay_to=NEW_ADDR, amount_usd="0.01")
        self.assertTrue(caught.exception.result.drift_detected)
        self.assertEqual(len(self.alarms), 1)
        self.assertEqual(self.alarms[0][0], "api.merchant.example")
        self.process_payment.assert_not_called()

    def test_blocks_zero_burn_denylisted_and_malformed_addresses(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        for bad_addr in (ZERO_ADDR, DEAD_ADDR, EVIL_ADDR, "not-an-address"):
            with self.assertRaises(PayToValidationError):
                executor.pay(merchant_host="api.merchant.example", pay_to=bad_addr, amount_usd="0.01")
        self.process_payment.assert_not_called()

    def test_unknown_merchant_fails_closed_without_directory(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        with self.assertRaises(PayToValidationError) as caught:
            executor.pay(merchant_host="unseen.example", pay_to=NEW_ADDR, amount_usd="0.01")
        self.assertEqual(caught.exception.result.reason, "unknown_merchant_no_directory_configured")
        self.process_payment.assert_not_called()

    def test_unknown_merchant_uses_directory_and_fails_closed_on_error(self):
        ok_validator = PayToValidator(self.store, directory_lookup=lambda h, a: h == "new.example" and a == NEW_ADDR)
        ok_exec = GuardedPaymentExecutor(ok_validator, self.process_payment)
        ok_exec.pay(merchant_host="new.example", pay_to=NEW_ADDR, amount_usd="0.01")
        self.process_payment.assert_called_once()

        self.process_payment.reset_mock()
        err_validator = PayToValidator(
            self.store, directory_lookup=lambda h, a: (_ for _ in ()).throw(TimeoutError("down"))
        )
        err_exec = GuardedPaymentExecutor(err_validator, self.process_payment)
        with self.assertRaises(PayToValidationError) as caught:
            err_exec.pay(merchant_host="new.example", pay_to=NEW_ADDR, amount_usd="0.01")
        self.assertIn("directory_lookup_error", caught.exception.result.reason)
        self.process_payment.assert_not_called()

    def test_full_https_url_normalizes_and_rejects_bad_hosts(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        receipt = executor.pay(
            merchant_host="https://API.Merchant.Example/v1/paid",
            pay_to=GOOD_ADDR,
            amount_usd="0.01",
        )
        self.assertEqual(receipt, {"status": "OK"})
        self.process_payment.assert_called_once()
        self.assertEqual(self.process_payment.call_args.kwargs["merchant_host"], "api.merchant.example")

        self.process_payment.reset_mock()
        for bad_host in (
            "https://user:pass@api.merchant.example",
            "api.merchant.example/evil",
            "ftp://api.merchant.example",
            "api.merchant.example?x=1",
        ):
            with self.assertRaises(PayToValidationError):
                executor.pay(merchant_host=bad_host, pay_to=GOOD_ADDR, amount_usd="0.01")
        self.process_payment.assert_not_called()

    def test_denylist_takes_precedence_over_allowlist(self):
        store = MerchantAllowlistStore(
            allowlist={"api.merchant.example": [GOOD_ADDR]},
            denylist=[GOOD_ADDR],
        )
        executor = GuardedPaymentExecutor(PayToValidator(store), self.process_payment)
        with self.assertRaises(PayToValidationError) as caught:
            executor.pay(merchant_host="api.merchant.example", pay_to=GOOD_ADDR, amount_usd="0.01")
        self.assertEqual(caught.exception.result.reason, "denylisted_address")
        self.process_payment.assert_not_called()

    def test_drift_callback_exception_does_not_mask_block(self):
        def failing_alarm(host, expected, actual):
            raise RuntimeError("SNS unavailable")

        store = MerchantAllowlistStore(
            allowlist={"api.merchant.example": [GOOD_ADDR]},
            on_address_drift=failing_alarm,
        )
        executor = GuardedPaymentExecutor(PayToValidator(store), self.process_payment)
        with self.assertRaises(PayToValidationError) as caught:
            executor.pay(merchant_host="api.merchant.example", pay_to=NEW_ADDR, amount_usd="0.01")
        self.assertTrue(caught.exception.result.drift_detected)
        self.process_payment.assert_not_called()

    def test_rejects_non_positive_or_invalid_amount_usd(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        for bad_amount in ("0", "-0.01", "NaN", "Infinity", "abc"):
            with self.assertRaises(ValueError):
                executor.pay(merchant_host="api.merchant.example", pay_to=GOOD_ADDR, amount_usd=bad_amount)
        self.process_payment.assert_not_called()

    def test_max_amount_usd_ceiling_and_invalid_init(self):
        with self.assertRaises(ValueError):
            GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment, max_amount_usd="0")

        executor = GuardedPaymentExecutor(
            PayToValidator(self.store),
            self.process_payment,
            max_amount_usd="1.00",
        )
        executor.pay(merchant_host="api.merchant.example", pay_to=GOOD_ADDR, amount_usd="1.00")
        self.process_payment.assert_called_once()

        self.process_payment.reset_mock()
        with self.assertRaises(ValueError):
            executor.pay(merchant_host="api.merchant.example", pay_to=GOOD_ADDR, amount_usd="1.01")
        self.process_payment.assert_not_called()

    def test_from_json_file_loads_allowlist_and_denylist(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config_path = Path(temp.name) / "allowlist.json"
        config_path.write_text(
            json.dumps(
                {
                    "allowlist": {"api.merchant.example": [GOOD_ADDR]},
                    "denylist": [EVIL_ADDR],
                }
            ),
            encoding="utf-8",
        )
        store = MerchantAllowlistStore.from_json_file(config_path)
        self.assertEqual(store.expected_for("api.merchant.example"), frozenset({GOOD_ADDR}))
        self.assertEqual(store.is_blocked(EVIL_ADDR), "denylisted_address")

    def test_rejects_empty_dns_labels_and_bare_ports(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        for bad_host in ("api..merchant.example", "api.merchant.example:443", "a" * 64 + ".example.com"):
            with self.assertRaises(PayToValidationError):
                executor.pay(merchant_host=bad_host, pay_to=GOOD_ADDR, amount_usd="0.01")
        self.process_payment.assert_not_called()

    def test_normalizes_whitespace_padded_amount_usd(self):
        executor = GuardedPaymentExecutor(PayToValidator(self.store), self.process_payment)
        executor.pay(merchant_host="api.merchant.example", pay_to=GOOD_ADDR, amount_usd=" 0.05 ")
        self.assertEqual(self.process_payment.call_args.kwargs["amount_usd"], "0.05")


if __name__ == "__main__":
    unittest.main()
