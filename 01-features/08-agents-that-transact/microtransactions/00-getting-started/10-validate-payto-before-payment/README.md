# Validate x402 `payTo` Before Calling `ProcessPayment`

## Introduction

The [AgentCore Payments security guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-security-best-practices.html)
notes that AgentCore Payments does not enforce `payTo` restrictions server-side, so applications
must validate the recipient address before calling `ProcessPayment` and alarm on unexpected
address changes for known merchants.

This sample provides a small, dependency-free, fail-closed validator (`payto_validator.py`) that
wraps your `ProcessPayment` call so rejected addresses never reach the signing API.

## Architecture

```
x402 402 Payment Challenge (merchant_host, payTo)
        │
        ▼
GuardedPaymentExecutor.pay(...)
        │
        ▼
PayToValidator.validate(merchant_host, payTo)
   ├── 1. Syntax & EVM address normalization (0x + 40 hex chars)
   ├── 2. Reject zero / burn / denylisted addresses
   ├── 3. Known merchant?
   │        ├── Matches allowlist ──► ALLOW
   │        └── Mismatch          ──► FIRE DRIFT ALARM + BLOCK
   └── 4. Unknown merchant?
            ├── Directory lookup confirms pair ──► ALLOW
            └── Missing / unlisted / error     ──► FAIL CLOSED (BLOCK)
        │
        ▼ (only when allowed=True)
ProcessPayment(...)
```

## Prerequisites

- Python 3.10+
- No AWS credentials or funds are required to run the offline demo or unit tests.

## Usage

Run the offline demonstration:

```bash
python validate_payto_demo.py
```

Run the unit tests:

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

### Integrating with `ProcessPayment`

Pass your real `ProcessPayment` wrapper to `GuardedPaymentExecutor` and connect
`on_address_drift` to your alerting pipeline (for example, Amazon CloudWatch / SNS):

```python
from payto_validator import GuardedPaymentExecutor, MerchantAllowlistStore, PayToValidator

store = MerchantAllowlistStore(
    allowlist={"api.merchant.example": ["0x1111111111111111111111111111111111111111"]},
    on_address_drift=send_sns_alarm,
)
executor = GuardedPaymentExecutor(
    validator=PayToValidator(store, directory_lookup=query_x402_directory),
    process_payment=call_agentcore_process_payment,
)
```

## Sample Output

```text
=== Allowlisted merchant ===
  ALLOWED -> {'status': 'SIMULATED_OK', 'merchant': 'api.merchant.example', 'payTo': '0x1111...1111', 'amountUsd': '0.01'}
=== Merchant payTo drift ===
  [!] ALARM: payTo changed for api.merchant.example: expected=['0x1111...1111'] actual=0x9999...9999
  BLOCKED -> payTo drift detected for known merchant api.merchant.example
=== Zero/burn address ===
  BLOCKED -> burn_or_zero_address
=== Unknown merchant in directory ===
  ALLOWED -> {'status': 'SIMULATED_OK', 'merchant': 'new-api.example.com', 'payTo': '0x2222...2222', 'amountUsd': '0.01'}
```

## Security Notes

- The validator is **fail-closed**: unknown merchants without a positive directory match, malformed
  addresses, burn/zero addresses, and directory outages all raise `PayToValidationError` before
  `process_payment` is invoked.
- Always treat `on_address_drift` alarms as potential DNS, CDN, or seller compromise events.

## Clean Up

This sample creates no AWS resources and moves no real funds.
