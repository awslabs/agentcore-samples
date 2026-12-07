# Optional: create a Stripe test connector

Use this helper only if you have no payment connector yet. It works with Stripe only, in test mode.
`setup.sh`, `run.sh` and `cleanup.sh` never call it. The sample itself makes no Stripe call.

The AgentCore developer guide
[sets up Stripe, PayPal and Amazon Pay connectors](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-setup.html)
with the console, the AWS CLI or an AWS SDK. This helper uses the AWS SDK for Python (Boto3).

## The restricted key

Create a restricted key in the Stripe Dashboard, in test mode, with these permissions on Stripe resources, as
[Set up Stripe](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-stripe.html) in the
developer guide lists them:

- Write: Customers, PaymentIntents, SetupIntents and Checkout Sessions.
- Read: Charges and PaymentMethods.
- Write on PaymentMethods, only if you cancel SETUP payment intents after the buyer saves a payment method.

The sample itself only creates payment intents. The later payment steps need the rest.

## Create

```bash
export STRIPE_RESTRICTED_KEY=...          # a Stripe restricted test-mode key; live keys are refused
./scripts/stripe_resources.sh create      # then ./setup.sh
```

`create` needs `config.yaml` (`region`, `project`, `tags`) and AWS credentials. Before any AWS call, it checks
that the installed Boto3 can create a Stripe connector. Boto3 1.44.15 and later can, and the helper installs
the pinned version.

It reads the key from the environment variable named by `bootstrap.stripe_key_env` (default
`STRIPE_RESTRICTED_KEY`), or from a hidden prompt, and prints only `stripe key: ok`. There is no option for the
key, so it stays out of your shell history. It creates, each recorded in `state/bootstrap.json`:

- the Secrets Manager secret `<project>/stripe-restricted-key`, in your account;
- the credential provider `<project>-stripe`, which reads the key from that secret (`restrictedKeySource`
  EXTERNAL);
- the payment manager role `<project>-payments`;
- the payment manager `<project>payments`, created without tags and tagged once READY;
- the MANUAL connector `<project>stripe`, tagged once READY.

It then writes the manager ARN and the connector ID into the empty `payments.payment_manager_arn` and
`payments.payment_connector_id` lines of `config.yaml`, so the ARN never appears in your terminal. If either key
already holds a different value, it stops with exit 2 and names the key. A rerun reuses what is recorded.

### If create stops partway

Rerun `./scripts/stripe_resources.sh create`. It finishes on its own, with nothing to delete by hand, even when
the earlier run stopped right after an AWS create call and before recording the result:

- `state/bootstrap.json` holds a random state ID. The secret, the role and the credential provider are tagged
  `cc-state-id` with it.
- The manager and connector create calls send a clientToken saved before the call, so a rerun after a timeout
  or a server error gets the first create back instead of a second resource.
- If a name already exists, the rerun adopts the resource only when it belongs to this state: the secret, role
  or credential provider by its `cc-state-id` tag, the manager by using this state's role, and the connector by
  being on this state's manager with this state's credential provider.
- A resource with the same name that belongs to another clone (for example, another copy of the sample with the
  default `project`) is never adopted, restored or overwritten. Create stops with exit 2 and asks you to change
  `project`.

## Delete

```bash
./scripts/stripe_resources.sh delete [--yes]
```

It prints the plan, asks y/N, and deletes the connector, manager, credential provider, secret (with a recovery
window of `bootstrap.secret_recovery_days`) and role, with the same ownership checks as cleanup. It refuses while
the sample is still deployed on that manager: run `./cleanup.sh` first.

When every delete works, `state/bootstrap.json` keeps only its state ID. A later `create` within the recovery
window restores the same secret (it still carries that state ID) and stores the key you give it.

`./scripts/stripe_resources.sh --help` prints the usage without preparing anything.
