# Troubleshooting

| What happens | What the agent sees | What happens behind it |
|---|---|---|
| A tool call is denied by Policy | "The store's policy did not allow this call..." | The gateway returns an MCP error and the tool never runs. The agent tells the shopper and stops |
| The agent sends a wrong `expected_total` | `total_mismatch` with the cart total | Nothing is reserved and Payments is not called |
| The cart quantity would go over a cap | `quantity_limit` | The cart is unchanged |
| The cart expired (60 minutes) or was checked out | `cart_expired` or `cart_checked_out` | The next `add_to_cart` starts a new cart |
| Two calls change the same cart at once | `cart_busy` | One conditional write lost; the agent may retry once |
| Payments times out, or still returns 429, 500, 502, 503 or 504 after the retries (or the Lambda runs out of time for another one) | The error code, and "this checkout has an unknown outcome ... call checkout once more with the same cart_id and expected_total" | The cart stays CHECKING_OUT with its saved `clientToken` and reservation, and doesn't expire. The agent calls checkout once more; the retry reuses the token, so no second intent |
| A final error from Payments after any retried attempt (a retried checkout, or a retry within the same call) | The error code, and the unknown-outcome message | The retry sends the lines and prices stored with the lock, so a catalog change can't refuse it, but it uses the current config, so no error proves the first attempt created nothing. The cart keeps its token and reservation until the checkout succeeds or the lock is 24 hours old |
| A cart stayed locked for 24 hours | `cart_reopened` | The next checkout or `add_to_cart` reopened it. Its amount stays counted on its day: a sent request always counts against the daily limit. Call checkout again to start a new payment |
| A checkout was refused, and the buyer's daily limit is lower than expected | `buyer_limit_exceeded` on a later checkout | A checkout's amount counts once its request reaches Payments, even if Payments rejected it. The limit resets the next UTC day |

| Message | What to do |
|---|---|
| `payments.payment_manager_arn: not found ...` (exit 2) | The manager does not exist in this account and Region, or the credentials cannot read it |
| `... is CREATING, not READY` (exit 2) | Wait for the manager or connector to be READY, then rerun |
| "The installed Boto3 doesn't include the AgentCore Payments APIs" (exit 2) | Upgrade Boto3 to 1.44.15 or later. The scripts install the pinned version in `.venv`; if you run the Python modules another way, upgrade that environment |
| Policy create fails with "Overly Restrictive" | A forbid was validated without a matching permit. Keep a permit for each forbidden action if you edit the Cedar files, then rerun `./setup.sh` |
| "AgentCore CLI project resources ...: kept until every Cedar policy is deleted" | A Cedar policy could not be deleted, so cleanup kept the Runtime, gateway and policy engine to avoid orphaning it. Fix the cause (for example permissions), then rerun `./cleanup.sh` |
| "cannot be assumed" or "not authorized ... AssumeRole" right after setup creates roles | New IAM roles can take a short time to work. Setup retries a Boto3 call 6 × 10 s only when the error names "assume" and "not authorized" or "cannot be assumed", and `agentcore deploy` 3 × 60 s. Any other permission error stops setup at once: add the missing permission |
| "gateway is not protected" | An unsigned call did not get 401. Setup stops before any agent run |
| "`<key>` changed since the last setup" | A cold key changed. Run `./cleanup.sh`, then `./setup.sh` |
| Setup stopped partway (Ctrl+C, a lost connection, a closed laptop) | Rerun `./setup.sh`. Each resource it creates is tagged `cc-state-id` with an ID kept in `state/resources.json`, so the rerun adopts a resource the stopped run created but didn't record. Nothing needs deleting by hand |
| "... exists and was not created by this sample; change `project`" (exit 2) | A resource with this name exists without this deployment's `cc-state-id` tag, for example from another copy of the sample in the same account and Region. Set another `project` in `config.yaml`, or run `./cleanup.sh` from the copy that created it |
