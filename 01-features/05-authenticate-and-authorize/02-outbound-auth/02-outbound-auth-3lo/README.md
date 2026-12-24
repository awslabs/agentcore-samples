# Google Calendar delegated consent

Follow the [shared desktop consent workflow](../DELEGATED_CONSENT.md) for the exact provider scope and callback requirements. The caller uses an existing workload and provider; Identity binds the authorization to the requesting user's JWT. No model or chat deployment is needed to test consent.

The [local callback helper](oauth2_callback_server.py) remains at this path for existing developer-guide links. It stores one user identifier in memory: do not expose it as a shared multi-user callback service. The shared desktop workflow above does not require this helper.

The [older walkthrough](https://github.com/awslabs/agentcore-samples/tree/5cca7e89f8109115766b9f7df3f0b7e98ca9eab1/01-features/05-authenticate-and-authorize/02-outbound-auth/02-outbound-auth-3lo) additionally demonstrated calendar event retrieval, the Cognito chat UI and the automatically deployed model. Those capabilities are not part of the replacement. Reconcile old resources using their original IDs; never remove a shared provider or pool by name.
