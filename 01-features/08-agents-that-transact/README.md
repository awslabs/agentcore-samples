# Agents that transact: Amazon Bedrock AgentCore payments

Amazon Bedrock AgentCore payments is a fully managed service that lets AI agents make and accept
payments. The samples in this folder cover both sides: agents that pay for the resources they use,
and shopping agents that take payments from buyers on a merchant's behalf.

![Your agent and your app use one AgentCore payments API, with PSP or wallet provider support, orchestration and settlement, buyer authorization, spending controls and observability, for stablecoin microtransactions and for card, wallet and other PSP payments](images/agentcore-payments-overview.png)

The [AgentCore payments documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments.html)
explains each part of the service.

AgentCore payments is generally available. Read about the latest features in the
[launch blog post](https://aws.amazon.com/blogs/machine-learning/amazon-bedrock-agentcore-payments-is-now-generally-available-enabling-agents-to-transact-safely-and-autonomously-at-scale/).

## Contents

| Folder | What the samples show |
| --- | --- |
| [`microtransactions/`](microtransactions/) | Agents that pay for paid APIs, MCP servers and content with stablecoin microtransactions over x402 and the Machine Payments Protocol (MPP), or with AWS Billing for AWS Marketplace products. Covers wallet setup, payment limits, deploying to AgentCore Runtime and multi-agent budgets. |
| [`agentic-commerce/`](agentic-commerce/) | Shopping agents that take payments from buyers. The agent builds the cart, the buyer approves the purchase, and the merchant's backend takes the payment through its own payment service provider (PSP) or wallet provider account: Amazon Pay, Stripe or PayPal. |

## Where to start

If your agent spends money for a user, for example to buy API calls, data or content, start with
[`microtransactions/`](microtransactions/). Its first tutorial,
[`00-getting-started/00-setup-agentcore-payments/`](microtransactions/00-getting-started/00-setup-agentcore-payments/),
creates the IAM roles and payment resources that the other tutorials depend on.

If you're a merchant whose customers shop through an AI agent, start with
[`agentic-commerce/`](agentic-commerce/). Begin with the front-end checkout starter template, then
follow the usage guide for your PSP or wallet provider.

## How the two kinds of payment differ

Both use the same payment manager, keep provider credentials in AgentCore Identity, and send
observability data to Amazon CloudWatch. What changes is who pays and where the money goes.

In a microtransaction, your agent is the buyer. It pays from a wallet within the spending limits of
a payment session, and the seller is a paid API, MCP server or website.

In agentic commerce, your agent works for the merchant. It builds the cart, and the merchant's
backend creates a payment intent for it. The buyer approves the merchant, the number of items and
the total in a widget that AgentCore payments hosts, and the backend then takes the payment. Funds
move from the buyer to the merchant's own PSP or wallet provider account, outside AWS.

## Test accounts and charges

The microtransaction samples use testnets with free test USDC by default. The exception is
[`pay-for-x402-aws-marketplace`](microtransactions/02-use-cases/pay-for-x402-aws-marketplace/),
which pays with AWS Billing and makes real charges on your AWS bill. The agentic commerce samples
run against PSP or wallet provider sandbox accounts.

## Resources

- [AgentCore payments documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments.html)
- [Accept payments for agentic commerce](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html)
- [AgentCore payments quick start](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-getting-started.html)
