# Okta Setup — Two-Client OBO Topology (Optional Deep-Dive)

**This document is optional.** `setup_okta.py` (run by notebook `01-deploy-idp.ipynb`) automates everything described here — both Okta apps, the custom authorization server, scopes, groups, users, and the access policy. You do **not** need to read this to deploy the demo.

Read it if you want to:

- **understand** the two-app topology the OBO path depends on,
- **reproduce it by hand** in the Okta admin console (an alternative to running the script), or
- **troubleshoot** a failing OBO token exchange.

For the end-to-end concepts (the two identity-propagation patterns, the access-control scenarios) see the top-level [README.md](../../README.md) and [scenarios.md](../../scenarios.md). For the CLI deploy sequence see [../README.md](../README.md).

**Two sections here are worth reading even if you skip the rest:** [what the API token must be allowed to do](#what-the-api-token-must-be-allowed-to-do) and [what teardown removes and what survives](#what-teardown-removes-and-what-survives).

---

## What you bring, and what the sample builds

| | |
|---|---|
| **You bring** | An Okta tenant — the free **Okta Integrator Free Plan** ([developer.okta.com/signup](https://developer.okta.com/signup), formerly "Developer Edition") is enough — and an **admin API token**. |
| **You set** | `OKTA_ORG_URL` and `OKTA_API_TOKEN` in `.env`. The first run saves `OKTA_APP_CLIENT_SECRET` and `OKTA_OBO_CLIENT_SECRET` to the `.env` it loaded; set one by hand only if it is missing (see [If the apps already exist](#if-the-apps-already-exist)). Copy [`../../.env.example`](../../.env.example) to `.env` at the sample root; `deployment/.env` works too, and the loader prints which file it read. |
| **The sample builds** | Everything else: 1 custom authorization server, 2 OIDC apps, 5 scopes, a `groups` claim, an access policy + rule, 3 groups, 5 test users. Enumerated under [What `setup_okta.py` builds](#what-setup_oktapy-builds). |
| **The sample removes** | Everything it built, on teardown — plus the `okta-*` SSM keys. See [what survives](#what-teardown-removes-and-what-survives). |

### If the apps already exist

On a second run, `setup_okta.py` reuses `lakehouse-agent-app` and `lakehouse-obo-exchange-client` by name. Okta returns a client secret in full when it creates an app and can return it masked later, and a masked value cannot be used. So the run that creates the apps saves both secrets to the `.env` file the loader reports reading (the sample root `.env` or `deployment/.env`), as `OKTA_APP_CLIENT_SECRET` (login app) and `OKTA_OBO_CLIENT_SECRET` (exchange app), and a later run reads them from there. Generate one by hand only if it is missing, for example for apps created by an earlier version of this sample or after the `.env` file was lost. The script then stops before it stores anything and tells you which app it needs. Generate a new secret for that app in the Okta admin console (Applications > the app > General > Client Secrets > Generate new secret), add it to that `.env` file under the same name, and run the step again. The script never prints these values.

### What the API token must be allowed to do

An Okta API token **inherits the role of the admin who creates it**, and `setup_okta.py` writes to four distinct admin surfaces:

| The script creates | Okta admin capability needed |
|---|---|
| Custom authorization server, scopes, `groups` claim, access policy + rule | manage **authorization servers** |
| User-login OIDC app + OBO exchange app | manage **applications** |
| `policyholders`, `adjusters`, `administrators` | manage **groups** |
| 5 test users + their group assignments | manage **users** |

**Create the token as a Super Admin**, or as a custom admin role granted all four. On a free demo tenant Super Admin is the pragmatic choice; on a shared or corporate tenant, make a purpose-built custom admin role and delete it when you are finished.

> **There is no pre-flight permission check.** `setup_okta.py` starts provisioning and discovers a missing permission only when Okta answers `403` — partway through, with some objects already created. If that happens, run `python verify_okta_setup.py` to see exactly what landed, widen the token's role, and re-run: the script is idempotent, so it picks up where it stopped.

### ⚠️ Idempotency works by adopting objects that share a name

Every create step first looks for an existing object with the same name and reuses it if found — `find_existing_app` matches on the app **label**, `find_existing_auth_server` on the server **name**, `find_existing_group` on `profile.name`, `find_existing_user` on the **login**. You will see lines like:

```
ℹ️  Reusing existing OIDC app: 0oa<...>
ℹ️  Group already exists: administrators (00g<...>)
ℹ️  Test user already exists: admin@example.com
```

**Read those as adoption notices, not just as "no work needed".** An adopted object is treated as the sample's from then on, and `cleanup_okta.py` deletes it by the same name — nothing records which objects the sample actually created.

The names at stake: apps `lakehouse-agent-app` and `lakehouse-obo-exchange-client`, authorization server `lakehouse-agent`, groups `policyholders` / `adjusters` / `administrators`, users `policyholder001@example.com`, `policyholder002@example.com`, `adjuster001@example.com`, `adjuster002@example.com`, `admin@example.com`.

The app and server names are distinctive enough that a collision is unlikely, and `example.com` is a reserved domain. **The three group names are not** — they are ordinary names, and this sample is aimed at insurance and claims teams whose org may well already have a group called `administrators`. If yours does, rename your group or rename the sample's (`GROUP_NAMES` appears in **both** `setup_okta.py` and `cleanup_okta.py` — change both). **Deploying into a dedicated free tenant removes the question entirely, and is the recommended path.**

---

## The two-client topology (and why two apps)

This demo provisions **one** custom Okta authorization server fronted by **two** Okta applications:

| App | Name | Type | Role | SSM keys |
|---|---|---|---|---|
| **User-login app** | `lakehouse-agent-app` | OIDC web app | Issues the **subject token** users sign in with (Authorization Code + PKCE; also `client_credentials` for M2M and `password` for token inspection) | `okta-app-client-id`, `okta-app-client-secret` |
| **OBO exchange app** | `lakehouse-obo-exchange-client` | API Services (`client_secret_basic`) | Performs the RFC 8693 **token exchange** for the OBO_Gateway | `okta-obo-client-id`, `okta-obo-client-secret` |

**Rule: the client that performs the token exchange MUST be different from the client that issued the subject token.** Okta rejects a single app attempting both legs with `unsupported_token_exchange_flow`. This is why the demo ships two apps under one authorization server rather than one. (This is Okta-specific — see the Okta-vs-Entra note below.)

### Which app powers which OAuth2 credential provider

The demo creates two AgentCore Identity credential providers. They share the same authorization server but authenticate as **different** apps — do not conflate them:

| Provider | Used by | Grant / leg | Authenticates as |
|---|---|---|---|
| `lakehouse-mcp-okta-oauth-provider` | Interceptor_Gateway target | `client_credentials` (gateway → Claims MCP M2M) | **user-login app** (`okta-app-client-*`) |
| `lakehouse-obo-okta-provider` | OBO_Gateway target | `TOKEN_EXCHANGE` (RFC 8693, on-behalf-of) | **OBO exchange app** (`okta-obo-client-*`) |

Wiring the OBO provider to `okta-app-client-*` (the user-login app) reproduces the `unsupported_token_exchange_flow` failure. The shipped `5b-obo-gateway-setup/03_create_oauth_provider.py` reads `okta-obo-client-*` for exactly this reason.

---

## What `setup_okta.py` builds

### Custom authorization server

- **Audience:** `api://lakehouse-api` (the `aud` claim both gateway/runtime authorizers validate).
- **Scopes:** `claims.query`, `claims.submit`, `claims.update`, `claims.approve`, `opensearch.search`. None is marked `default` — every token request must declare its scope explicitly (the multi-tenant-correct posture).
- **`groups` claim:** a claim rule emits the user's group memberships (`value: '.*'`, always included) so the Interceptor_Gateway can map groups to tenant roles.

### Access policy + rule

Okta does **not** auto-create an access policy when you create a custom authorization server — without one, every token request returns `access_denied: Policy evaluation failed`. `setup_okta.py` creates a single policy + rule covering both apps:

- **`clients.include`** lists **both** client IDs — the user-login app **and** the OBO exchange app. The OBO exchange is evaluated against the *exchanging* client, so the exchange app must appear here.
- **rule `grantTypes.include`** lists `authorization_code`, `client_credentials`, `password`, and `urn:ietf:params:oauth:grant-type:token-exchange`. The token-exchange grant must be permitted at the policy-rule level **in addition to** being enabled on the exchange app itself.

> The shipped rule grants the built-in `EVERYONE` group access to all scopes as a tutorial simplification. A production deployment would tighten this to per-client / per-scope / per-group least-privilege rules.

### Groups + users

- **Groups:** `policyholders`, `adjusters`, `administrators`.
- **Users:** `policyholder001/002@example.com` (policyholders), `adjuster001/002@example.com` (adjusters), `admin@example.com` (administrators). Default password `TempPass123!`; Okta requires a password change (and may require authenticator/MFA enrollment) on first login.

### OBO provider `customParameters`

The OBO token-exchange request needs two extra body parameters, set on the **OBO_Gateway target** (`5b-obo-gateway-setup/04_create_obo_gateway.py`, not in this directory):

```
audience           = api://lakehouse-api
subject_token_type = urn:ietf:params:oauth:token-type:access_token
```

AgentCore forwards a target's `oauthCredentialProvider.customParameters` as token-request body params. See the [`5b-obo-gateway-setup`](../5b-obo-gateway-setup/) scripts.

---

## Troubleshooting: the four token-exchange gates

A working Okta OBO exchange must satisfy four conditions. If `GetResourceOauth2Token` (or the gateway's tool sync) fails, match the Okta error to the fix below:

| Okta error | Symptom / cause | Fix |
|---|---|---|
| `unauthorized_client` | The token-exchange grant is not permitted for the exchanging client — at the **app** level, the **policy-rule** level, or both. | Ensure `urn:ietf:params:oauth:grant-type:token-exchange` is on **both** the exchange app's grant types **and** the auth-server policy rule's `grantTypes.include`. |
| `missing_token_request_parameter` | The exchange request has no `audience`. | Set the OBO target's `customParameters.audience = api://lakehouse-api`. |
| `invalid_subject_token_type` | The default subject-token type (`...:token-type:jwt`) is not accepted for Okta OBO. | Set the OBO target's `customParameters.subject_token_type = urn:ietf:params:oauth:token-type:access_token`. |
| `unsupported_token_exchange_flow` | The exchanging client is the **same** app that issued the subject token. | Use the dedicated exchange app; point the OBO credential provider at `okta-obo-client-*`, not `okta-app-client-*`. |

> **Teaching callout — "provider created / READY" is not proof the exchange works.** `create_oauth2_credential_provider` validates only the AWS-side schema; **Okta is not contacted until the first live `GetResourceOauth2Token`**. A provider can sit at `READY` while the exchange still fails one of the four gates above. Always validate the OBO path with a real exchange (notebook `07-optional-multi-user-isolation-test` or a smoke call), never with provider creation alone.

**Where to look in Okta.** When an exchange fails, open the Okta Admin Console's **System Log** and filter on the event type `app.oauth2.as.token.grant`. Each exchange attempt is logged there with its outcome and, on failure, the Okta error code to match against the table above. The same entry shows the request as Okta received it, such as the subject token type (a quick way to confirm the `subject_token_type` override took effect) and the requested and granted scopes. Clearing one gate can expose the next, so check the log again after each fix.

One more condition, outside the four gates:

- **DPoP must be disabled on both Okta apps** (the user-login app that issues the subject token and the exchange app). AgentCore Identity relays the token and does not hold the DPoP key, so with DPoP required the exchange fails with `invalid_dpop_proof`. This pitfall is documented in the AWS post below.

AWS documents the same pitfalls in [Implement on-behalf-of token exchange for multi-tenant agents with Amazon Bedrock AgentCore Gateway](https://aws.amazon.com/blogs/machine-learning/implement-on-behalf-of-token-exchange-for-multi-tenant-agents-with-amazon-bedrock-agentcore-gateway/) (July 2026); see its "Common pitfalls" section.

---

## Okta vs Entra (sibling-IdP note)

The two-client requirement is **Okta-specific**. Okta uses `TOKEN_EXCHANGE` (RFC 8693) and needs **two** clients (user-login + dedicated exchange). Microsoft Entra ID uses `JWT_AUTHORIZATION_GRANT` (RFC 7523) and is **single-client**. A future Ping sibling is RFC 8693 like Okta (expect two-client).

---

## Verify your setup

After running notebook `01-deploy-idp.ipynb` (or building the topology by hand), run the read-only verifier:

```bash
cd deployment/1-okta-setup
python verify_okta_setup.py                  # Okta-only checks (no AWS gateway dependency)
python verify_okta_setup.py --check-provider # also cross-checks the 5b OBO provider wiring (after 05b deploys)
```

It confirms both apps exist, the exchange app carries the token-exchange grant, the policy includes the exchange client, the rule permits the token-exchange grant, and the scopes/groups/users are present. It is read-only and never modifies anything. Each ❌ points back to the gate table above.

---

## What teardown removes, and what survives

**The teardown can reach into your Okta tenant, but only when you turn it on.** `09-optional-cleanup.ipynb` **Step 8** branches on `IDP_PROVIDER`; on `okta`, its cell runs `cleanup_okta.py --yes` only when `RUN_OKTA_CLEANUP = True` (the default is `False`). With it on, this is what gets deleted:

| Removed by `cleanup_okta.py` | Matched by |
|---|---|
| User-login app `lakehouse-agent-app` | label |
| OBO exchange app `lakehouse-obo-exchange-client` | label |
| Custom authorization server `lakehouse-agent` (with its scopes, claim, policy and rule) | name |
| Groups `policyholders`, `adjusters`, `administrators` | `profile.name` |
| Users `policyholder001/002@example.com`, `adjuster001/002@example.com`, `admin@example.com` | login |
| The twelve `/app/lakehouse-agent/okta-*` SSM parameters | exact name |

**By default your Okta tenant is left untouched.** The Okta cell in Step 8 starts with `RUN_OKTA_CLEANUP = False` and prints what it left in place, and every other teardown step is Okta-independent. Run directly, `cleanup_okta.py` deletes nothing unless you pass `--yes`: without it, it prints what it would delete and exits with status 2. Pass `--keep-ssm` together with `--yes` if you also want the `okta-*` parameters kept.

**Deletion is by name, so re-read the adoption warning above before running it.** If your deploy log showed `ℹ️  … already exists` for an object you care about, that object will be deleted.

### 🔑 The one thing teardown cannot remove: your API token

| Survives | Why | What to do |
|---|---|---|
| **`OKTA_API_TOKEN`** | You created it by hand in the Okta admin console. The sample never created it, so it has no ownership over it and no way to revoke it. `cleanup_okta.py` deletes the `okta-api-token` **SSM copy** — that is a copy, not the credential. | **Revoke it:** Okta admin console → Security → API → Tokens → revoke. Then remove the line from your local `.env`. |

This is the mirror image of the usual cleanup worry. Everything else the sample touched in Okta is gone; the item most worth removing is the one the sample cannot reach. A live Okta management API token carries full administrative reach over the tenant for as long as it exists, so **treat revoking it as the final step of the walkthrough**, not an optional tidy-up.
