# Databricks per-user identity with native AgentCore Gateway token exchange

Per-user (on-behalf-of) access from an Amazon Bedrock AgentCore agent to a Databricks Managed MCP
server, using the Gateway's **native `TOKEN_EXCHANGE` grant type**. Unity Catalog enforces each end
user's own permissions, and the Databricks audit trail attributes activity to the human who asked.

No Lambda interceptor is required.

## Relationship to the interceptor sample

[`databricks-dbsql-per-user-delegation`](../databricks-dbsql-per-user-delegation) describes the historical implementation of this
outcome with a Gateway REQUEST interceptor, because it was written when Gateway supported only
`CLIENT_CREDENTIALS` and `AUTHORIZATION_CODE` for outbound auth. Gateway now supports `TOKEN_EXCHANGE`
natively, so the interceptor is no longer needed. The native path needs no account allowlisting once the
credential provider sets `onBehalfOfAuthenticationConfig.clientAuthenticationMethod` to `NO_CLIENT`
(see [Prerequisites](#prerequisites)); the historical implementation is linked for migration context, not recommended for new deployments.

## How it works

```
End user → agent → Gateway (validates inbound JWT)
                     │
                     ├─ RFC 8693 token exchange: inbound user JWT as subject_token
                     │  → Databricks /oidc/v1/token
                     │  → Databricks returns a token whose subject is the end user
                     │
                     └─ calls Databricks Managed MCP with that user-scoped token
                             → Unity Catalog enforces the end user's own grants
```

Three objects and no code: an inbound `CUSTOM_JWT` authorizer, a credential provider carrying
`onBehalfOfTokenExchangeConfig`, and an MCP target. See
[`working-config.json`](working-config.json) for the exact shape.

## Prerequisites

### AWS

1. **The credential provider must send no client authentication on the exchange.** Databricks issues a
   per-user token only when the exchange presents *no* client authentication. Set
   `onBehalfOfTokenExchangeConfig.onBehalfOfAuthenticationConfig.clientAuthenticationMethod` to
   `NO_CLIENT`, as in [`working-config.json`](working-config.json). It needs AWS CLI 2.39.0 or later, or
   an AWS SDK that includes the setting, and needs no account allowlisting. Without `NO_CLIENT` the Gateway
   authenticates with the `clientId` and `clientSecret`, and the exchange is refused unless the account was
   enabled under the earlier per-account arrangement. Set `NO_CLIENT` everywhere, including in accounts that
   were enabled that way. This is the single most common reason a correct configuration still fails.
   - **Updating an existing provider.** `update-oauth2-credential-provider` takes the whole
     `oauth2ProviderConfigInput`, so pass the provider's complete configuration with the setting added,
     not the new field alone. When the provider reaches the workspace through a VPC, leaving out
     `privateEndpoint` fails with
     `ValidationException: Cannot remove PrivateEndpoint configuration from CredentialProvider`. Leaving out
     `onBehalfOfTokenExchangeConfig` removes `NO_CLIENT`, with no error, and the exchange is then refused, so
     after any update confirm with `get-oauth2-credential-provider` that `onBehalfOfAuthenticationConfig` is
     still in the output. When the provider trusts a private CA, leaving out `certificateConfigurations`
     removes the saved CA configuration.
   - **Private endpoints.** Creating or updating a provider with a managed `privateEndpoint` also needs
     `iam:CreateServiceLinkedRole` and `ec2:CreateNetworkInterface` on the principal that makes the call,
     not on the Gateway execution role; a self-managed endpoint needs VPC Lattice permissions instead (see
     [Connect to private identity providers](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity-private-idp.html)).
   - **Placeholder client credentials.** With the client secret authentication methods, which are the
     default, creating the provider fails without a `clientId` and `clientSecret`, but with `NO_CLIENT` they
     are not sent on the on-behalf-of exchange, so placeholder values are fine when the target's
     `listingMode` is `DYNAMIC` or the target carries a static `mcpToolSchema` (see item 5). No Databricks
     service principal has to exist.
   - **`AWS_IAM_ID_TOKEN_JWT` did not work in our testing.** It creates a provider with neither field, but
     the Gateway still generated an IAM JWT assertion for the exchange (its execution role then needs
     `sts:GetWebIdentityToken`), and Databricks refused the exchange with `401 invalid_client`. Keep a client
     secret method with placeholder values.
2. **Gateway execution role.** In the Gateway flow this role is the caller of AgentCore Identity, so it
   needs `gatewayExecutionRolePolicy` from [`working-config.json`](working-config.json): Secrets Manager
   read on the token vault secret, KMS decrypt through Secrets Manager, and the AgentCore Identity token
   operations (`GetResourceOauth2Token` and the `GetWorkloadAccessToken*` actions). That covers the policy
   in [Set up outbound authorization for your gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-outbound-auth.html),
   and `NO_CLIENT` with a client secret method needs nothing beyond it. Keep `secretsmanager:GetSecretValue`
   even with `NO_CLIENT`: the secret is not sent, but Identity still reads it during the exchange. Do **not**
   pin these to one Region: a Region-pinned policy produces `AccessDenied`, which Gateway reports as
   `insufficient permissions for token exchange`, and that reads like an access problem with the
   feature when it is your own role. If the Gateway returns a bare `Token exchange failed.` with no reason
   after it, check this role as well: in one deployment that error cleared after the role's permissions
   were fixed.

### Databricks

3. **An account-level OAuth federation policy** whose issuer and audience match your identity provider,
   with `subject_claim` set to the claim that carries the user's identity (commonly `email`). Create it at
   the **account** level — that is what this configuration was verified against.
4. **Each end user must be a member of the target workspace.** Without membership the exchange resolves
   the identity correctly and then fails with
   `user '<identity>' is not a member of workspace <id>`. Identity mapping is working at that point;
   user provisioning is the gap.
5. **The end user's entitlements, not the service principal's.** With `NO_CLIENT` the credential
   provider's `clientId` and `clientSecret` are not sent on the exchange, so the token Managed MCP checks
   for the `workspace-access` and `databricks-sql-access` entitlements is the end user's. In our testing,
   a provider with placeholder client credentials, against a workspace with no service principals,
   delivered the end user's identity both with `listingMode` set to `DYNAMIC` and with a static
   `mcpToolSchema`. In the default listing mode the same configuration failed to sync with `Error parsing
   ClientCredentials response`, because that sync authenticates with the client credentials. That is the
   one configuration here that needs a real service principal.

## Why no client authentication is required

Databricks resolves the two cases differently. Against the same workspace, with the same subject token:

| Exchange | Result |
|---|---|
| **With** client authentication (client id and secret) | `400 invalid_grant` — Databricks looks for a *service principal* federation policy rather than the account user policy |
| **Without** client authentication | `200` — the returned token's subject is the end user |

Databricks advertises this in its OpenID configuration: `token_endpoint_auth_methods_supported`
includes `none`. `NO_CLIENT` on the credential provider is what makes the Gateway perform the second
kind of exchange.

## Preflight check

Nothing in the API or the console tells you which identity will actually arrive at Unity Catalog, and a
misconfigured on-behalf-of target can succeed while running as the shared service principal. Run the
check before you trust the path:

```bash
python check_obo_identity.py \
  --gateway-url https://<gateway-id>.gateway.bedrock-agentcore.<region>.amazonaws.com/mcp \
  --target-name <your-target> \
  --token "$END_USER_JWT" \
  --subject-claim email
```

`--token` is the end user's identity provider token, the one the agent presents to the Gateway, not a
Databricks token. With Microsoft Entra ID and the Azure CLI, for an app registration that exposes an
`access_as_user` scope:

```bash
END_USER_JWT=$(az account get-access-token --scope api://<idp-app-client-id>/access_as_user --query accessToken -o tsv)
```

In PowerShell, assign it with `$END_USER_JWT = az account get-access-token ...` and continue the
`python` command's lines with a backtick instead of a backslash. This needs the Azure CLI to be an
authorized client application of the API (Expose an API in the app registration), which is how our test
minted it. The token is v2.0 only when the app's manifest sets `requestedAccessTokenVersion` to 2;
otherwise it is v1.0, whose issuer, audience and claims differ (see the `allowedAudience` note under
Notes that save time, and the subject claim below).

The check creates and changes nothing. The identity query runs on a SQL warehouse that may be cold, so it
gets a 180s budget rather than the handshake's 60s — a cold start that timed out would otherwise be
reported as `UNKNOWN` for a target that is configured correctly. Override with `OBO_QUERY_TIMEOUT`.

The check also reads the token you pass and compares the claim your federation policy maps
(`--subject-claim`, default `email`) with the principal Unity Catalog reports. The shape of the principal
is weak evidence in both directions — a shared service account whose username is an email address looks
exactly like a human, and a workspace whose usernames are not email-shaped makes a real human look
unclassifiable — so an exact match against the claim outranks the shape either way. Two different
email-shaped identities are `IDENTITY_MISMATCH`.

A comparison that could not be made is `PER_USER_UNVERIFIED`, which exits non-zero on purpose: exit 0 on
an unverified check is the same green as a verified one, and that is the hole this exists to close. Two
common cases: a Cognito access token carries no `email` claim at all, and `sub` is an opaque GUID on both
Entra and Cognito, so it cannot be a Databricks username and its disagreement proves nothing. Point
`--subject-claim` at the claim your federation policy actually maps. An Entra v2.0 access token may not
carry `email` either: in our test it carried `preferred_username` and neither `email` nor `upn`, so map
`preferred_username` in the federation policy and pass `--subject-claim preferred_username`, provided it matches
the user's Databricks username (an Entra UPN can differ from the email address, for guest users in particular). A v1.0
token in our test carried `upn` and no `email`.

Verdicts and exit codes:

| Verdict | Exit | Meaning |
|---|---|---|
| `PER_USER` | 0 | Unity Catalog saw the end user. Working. |
| `SERVICE_PRINCIPAL` | 1 | Ran as the shared identity. Check `grantType` is `TOKEN_EXCHANGE` on both the provider and the target. |
| `EXCHANGE_REFUSED` | 2 | The exchange was refused. Check the credential provider sets `onBehalfOfAuthenticationConfig.clientAuthenticationMethod` to `NO_CLIENT` and that its `discoveryUrl` is the workspace's, then check the Gateway execution role (prerequisite 2) and the other prerequisites. |
| `CALLER_PERMISSIONS` | 3 | Your own execution role. Check CloudTrail for `AccessDenied`. |
| `WORKSPACE_MEMBERSHIP` | 4 | Identity resolved; the user is not a workspace member. |
| `GATEWAY_UNREACHABLE` | 4 | The gateway URL itself was not reachable, so nothing was tested. Transport, not identity: check the URL, the Region in the hostname, and egress. |
| `UNKNOWN` | 4 | Could not determine; the report prints what was seen. That includes a tool call that succeeded but whose result held no principal the script could read, so check `detail` for the end user's name before concluding delegation is broken. |
| `INBOUND_TOKEN` | 5 | The token you presented was rejected before the exchange: expired, or an issuer or audience the authorizer does not accept. A wrong audience answers `403 insufficient_scope` at `initialize`; see the note below. |
| `PROVIDER_NOT_FOUND` | 6 | The credential provider named on the target does not exist where the gateway looked. Check `providerArn`, and that the provider is in the gateway's Region. |
| `TRANSIENT` | 7 | Rate limited, or a service error, including an HTTP 429 or 5xx whose text matches nothing more specific. Nothing is misconfigured on this evidence; retry. |
| `TARGET_REJECTED_TOKEN` | 8 | The exchange succeeded and Databricks rejected the delivered token. Check `all-apis` in the target's scopes, that the provider's discovery host matches the workspace host the target points at, and the caller's own permission on the warehouse, Genie space or function. |
| `TARGET_NOT_FOUND` | 9 | No tool matched `--target-name`, or the target contributed no tools — see the `listingMode` note below. A target whose status is `FAILED` lands here too, answering `Unknown tool:`. |
| `IDENTITY_MISMATCH` | 10 | Unity Catalog saw a human, but not the human in the token presented. Commonly a shared account with an email-shaped username. |
| `PER_USER_UNVERIFIED` | 11 | A human-shaped principal, but the claim could not be compared: absent from the token, or opaque. Not a pass. |

The `insufficient permissions for token exchange`, `is not a member of workspace`, `scopes, audience, or
IdP configuration` and `Authorization error when sending message` mappings were observed against a live
gateway, and so were the authorizer's own refusals behind `INBOUND_TOKEN`: `401 Missing Bearer token`,
`401 Invalid Bearer token` and `403 insufficient_scope`, all answered at `initialize`. The script recognises
them only on the `initialize` response, keyed on the JSON-RPC code together with the status the gateway sent
it with (`-32001` with 401, `-32002` with 403), since MCP also uses both numbers, then on their wording.
`insufficient_scope` is the standard RFC 6750 description, so a target's `403` behind `tools/call` can carry it
too: `tools/call` errors stay on the shared table, where that 403 wrapped as `Authorization error when sending
message` is `TARGET_REJECTED_TOKEN`. `TARGET_NOT_FOUND`
was observed as `Unknown tool:` against a `FAILED` target. `PROVIDER_NOT_FOUND`, `TRANSIENT`, the
`no target found for capability` form of `TARGET_NOT_FOUND` and the `inbound token is invalid` wording come
from the service-side message list supplied in review of this sample, and are not from a run of our own.

## Notes that save time

- **Set `mcp.mcpServer.listingMode` to `DYNAMIC`** on Managed MCP targets. Without it, target creation
  may fail with `Authorization error when sending message`. That failure reproduced consistently against
  some workspaces and not others, so set `DYNAMIC` rather than relying on eager listing. The same message
  also appears when the identity whose token reaches the endpoint lacks the entitlements in
  prerequisite 5, so confirm a direct call to the MCP endpoint works
  before concluding the gateway is at fault.
- **A static `mcpToolSchema` is the alternative to `DYNAMIC`.** It turns tool sync off, so it also works
  with placeholder client credentials. Its `inlinePayload` is a JSON object with a `tools` array, in the
  shape `tools/list` returns; a bare array is rejected with `mcpToolSchema must be an object with 'tools'
  array`. Nothing keeps it in step with the server's tools, so refresh it when they change.
- **A target whose status is `FAILED` contributes no tools**, and calling one of its tools answers
  `Unknown tool: <target>___<tool>`. The preflight reports that as `TARGET_NOT_FOUND`; check the target's
  status and `statusReasons` with `get-gateway-target`.
- **There are two discovery URLs, on two different hosts.** The authorizer's `discoveryUrl` is your
  identity provider's, because it validates the inbound token. The credential provider's is the Databricks
  workspace's, `https://<workspace-host>/oidc/.well-known/openid-configuration`, because it is where the
  token exchange is sent. Copying the identity provider's URL into the credential provider is an easy
  mistake, and it sends the exchange to the identity provider's token endpoint instead of Databricks.
- **Send the MCP protocol version the gateway returns from `initialize`.** It pins the session to that
  version and rejects a different one with `-32600`. The preflight script does this for you.
- **With a Cognito ID token, use `allowedAudience` rather than `allowedClients`** on the authorizer. ID
  tokens carry `aud` but no `client_id`, so `allowedClients` yields `403 insufficient_scope`.
- **A wrong `allowedAudience` also answers `403 insufficient_scope`, at `initialize`.** The wording suggests a
  missing OAuth scope, but the authorizer has accepted the token's signature and rejected its claims, most
  often `aud`. Decode the token and put its actual `aud` in `allowedAudience` (and in the Databricks
  federation policy). A Microsoft Entra v2.0 token always carries the application's client ID; a v1.0 token
  carries the resource it was requested for, often the `api://` Application ID URI, and its issuer is
  `sts.windows.net`, so the authorizer's `discoveryUrl` must match the token version too. If `aud` is right,
  check `allowedScopes` and any custom claim the authorizer requires.
- **When an exchange fails on a `DYNAMIC` target, that target contributes no tools and no error** to
  `tools/list`. A caller sees a short tool list with no explanation.
- **`exceptionLevel: DEBUG` populates `_meta.debug` in responses; it does not create log delivery.**
  Delivery needs a delivery source, a destination and a delivery.
- **`x-amzn-requestid` on an MCP response is the Gateway request id, not an AgentCore Identity one.**
  Use CloudTrail for the Identity side.
- **A serverless Databricks workspace** needs no credentials configuration, storage configuration, IAM
  role, bucket or VPC, and is the quickest way to stand up a test workspace.

## Tests

```bash
python -m unittest discover -v
```
