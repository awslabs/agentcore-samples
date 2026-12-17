/**
 * The AgentCore client, backed by the AWS SDK for JavaScript v3
 * (`@aws-sdk/client-bedrock-agentcore`).
 *
 * The payment operations need 3.1181.0 or later, which `package.json` pins. The client is loaded
 * on first use: if the package is missing, the checkout routes answer `AGENTCORE_CLIENT_MISSING`
 * instead of the backend failing to start.
 *
 * Credentials come from the Node process's default AWS credential chain (for example
 * `AWS_PROFILE`), and never reach the browser. Nothing here logs a request or a response: the
 * Buyer Approval URL is a bearer credential and partner data carries PSP secrets for the page.
 */
import type { AppConfig } from "../config/index.js";
import {
  AgentCoreNotConfiguredError,
  AgentCoreServiceError,
  type AgentCoreClient,
  type PaymentIntent,
} from "./index.js";

const SDK_MODULE = "@aws-sdk/client-bedrock-agentcore";

type Sdk = { send(operation: string, input: object): Promise<Record<string, unknown>> };

/** The real client when a payment manager is configured; otherwise one that explains what is missing. */
export function createAgentCoreClient(config: AppConfig): AgentCoreClient {
  if (!config.paymentManagerArn) return refusingClient();
  return createAwsAgentCoreClient({ region: config.region });
}

export function createAwsAgentCoreClient(options: { region: string }): AgentCoreClient {
  let loaded: Promise<Sdk> | undefined;
  const sdk = () =>
    (loaded ??= import(/* @vite-ignore */ SDK_MODULE).then((m: Record<string, any>) => {
      const client = new m["BedrockAgentCoreClient"]({ region: options.region });
      return { send: (operation: string, input: object) => client.send(new m[`${operation}Command`](input)) };
    }, () => {
      throw new AgentCoreNotConfiguredError("CLIENT_PACKAGE");
    }));

  async function call(operation: string, input: object): Promise<Record<string, unknown>> {
    const client = await sdk();
    try {
      return await client.send(operation, input);
    } catch (err) {
      // AWS SDK service exceptions carry the exception name, such as ConflictException. Log the
      // operation and that name, never the message: it can echo request values.
      const name = (err as { name?: unknown }).name;
      const code = typeof name === "string" && /^[A-Za-z]+$/.test(name) ? name : "AgentCoreError";
      const attempts = (err as { $metadata?: { attempts?: unknown } }).$metadata?.attempts;
      console.error(`AgentCore ${operation} failed: ${code}`);
      throw new AgentCoreServiceError(code, typeof attempts === "number" ? attempts : undefined);
    }
  }

  return {
    async createPaymentIntent(input) {
      return toPaymentIntent((await call("CreatePaymentIntent", input))["paymentIntent"]);
    },
    async createBuyerApprovalUrl(input) {
      const out = await call("CreateBuyerApprovalUrl", input);
      return {
        paymentIntentId: str(out["paymentIntentId"]),
        paymentIntentVersion: num(out["paymentIntentVersion"]),
        buyerApprovalUrl: str(out["buyerApprovalUrl"]),
        expiresAt: iso(out["expiresAt"]),
      };
    },
    async getPaymentIntent(input) {
      return toPaymentIntent((await call("GetPaymentIntent", input))["paymentIntent"]);
    },
    async initiatePaymentIntent(input) {
      const out = await call("InitiatePaymentIntent", input);
      return {
        paymentManagerArn: str(out["paymentManagerArn"]),
        paymentIntentId: str(out["paymentIntentId"]),
        paymentConnectorId: str(out["paymentConnectorId"]),
        partnerIntentReference: str(out["partnerIntentReference"]),
        partnerIntentData: out["partnerIntentData"],
      };
    },
    async authorizePaymentIntent(input) {
      return toPaymentIntent((await call("AuthorizePaymentIntent", input))["paymentIntent"]);
    },
    async cancelPaymentIntent(input) {
      return toPaymentIntent((await call("CancelPaymentIntent", input))["paymentIntent"]);
    },
  };
}

function refusingClient(): AgentCoreClient {
  const refuse = (): never => {
    throw new AgentCoreNotConfiguredError();
  };
  return {
    createPaymentIntent: refuse,
    createBuyerApprovalUrl: refuse,
    getPaymentIntent: refuse,
    initiatePaymentIntent: refuse,
    authorizePaymentIntent: refuse,
    cancelPaymentIntent: refuse,
  };
}

// ── Response validation: fail closed on anything unexpected ──────────────────────────────────

function invalid(): never {
  throw new AgentCoreServiceError("InvalidResponse");
}

function str(value: unknown): string {
  return typeof value === "string" && value.length > 0 ? value : invalid();
}

function num(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) ? value : invalid();
}

function iso(value: unknown): string {
  if (value instanceof Date) return value.toISOString();
  return str(value);
}

function toPaymentIntent(value: unknown): PaymentIntent {
  if (typeof value !== "object" || value === null) invalid();
  const pi = value as Record<string, unknown>;
  return {
    paymentIntentId: str(pi["paymentIntentId"]),
    version: num(pi["version"]),
    paymentConnectorId: str(pi["paymentConnectorId"]),
    buyerApprovalStatus: str(pi["buyerApprovalStatus"]) as PaymentIntent["buyerApprovalStatus"],
    status: str(pi["status"]) as PaymentIntent["status"],
  };
}
