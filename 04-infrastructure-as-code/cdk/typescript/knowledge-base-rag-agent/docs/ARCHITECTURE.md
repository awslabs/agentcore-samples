# Architecture: Bedrock AgentCore Template

## Architecture Overview

This sample deploys an AI agent on Amazon Bedrock AgentCore with persistent
memory and retrieval-augmented generation (RAG) over a managed Bedrock knowledge
base. It is sample code for non-production use.

```mermaid
graph TB
    %% User Interface Layer
    User[👤 User] --> WebUI[🌐 Web Interface<br/>Next.js]

    %% Content Delivery Network
    WebUI --> CloudFront[☁️ CloudFront CDN]

    %% CloudFront Routes
    CloudFront -->|Static Files| S3Web[📦 S3 Bucket<br/>Web Assets]
    CloudFront -->|API Calls| API[🔌 API Gateway]

    %% API Layer
    API --> Auth[🔐 Cognito]
    API --> Lambda[⚡ Lambda]

    %% AgentCore Layer
    Lambda -->|User's access token| AgentCoreRuntime[🤖 AgentCore Runtime<br/>Strands Agent<br/>Direct code, Python 3.13]
    AgentCoreRuntime --> AgentCoreMemory[🧠 AgentCore Memory<br/>STM + LTM]
    AgentCoreRuntime --> Bedrock[🔮 Bedrock<br/>Claude Sonnet 5.5]

    %% Data Storage Layer
    AgentCoreRuntime --> KnowledgeBase[🔍 Managed Knowledge Base<br/>Bedrock-managed vectors]
    KnowledgeBase --> S3Docs[📄 S3 Bucket<br/>Documents]

    %% Styling
    classDef userLayer fill:#e1f5fe
    classDef cdnLayer fill:#f3e5f5
    classDef apiLayer fill:#e8f5e8
    classDef agentLayer fill:#fff3e0
    classDef dataLayer fill:#fce4ec

    class User userLayer
    class WebUI,CloudFront cdnLayer
    class S3Web,API,Auth,Lambda apiLayer
    class AgentCoreRuntime,AgentCoreMemory,Bedrock agentLayer
    class KnowledgeBase,S3Docs dataLayer
```

## AgentCore Architecture

Amazon Bedrock AgentCore provides managed infrastructure for deploying AI
agents:

```
┌─────────────────────────────────────────────────────────────────┐
│                        Web Console                               │
│                    (CloudFront + S3)                            │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                      API Gateway                                 │
│            (REST API + Cognito) → Chat Lambda                   │
└─────────────────────────────────────────────────────────────────┘
                              │  user's OAuth access token
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                   AgentCore Runtime                              │
│     Strands agent, direct code deploy, Python 3.13 (arm64)      │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  • Claude Sonnet 5.5 (cross-Region inference profile)   │   │
│  │  • RAG via the managed knowledge base (Retrieve)        │   │
│  │  • Session isolation per user                           │   │
│  │  • Automatic scaling and lifecycle management           │   │
│  │  • X-Ray traces and runtime logs                        │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
│ AgentCore Memory│ │ Managed         │ │   S3 Documents  │
│  (STM + LTM)    │ │ knowledge base  │ │  (data source)  │
│                 │ │                 │ │                 │
│ • Semantic      │ │ • Managed       │ │ • PDF, TXT, MD  │
│ • User Prefs    │ │   embeddings    │ │ • DOCX, HTML    │
│ • Summarization │ │ • Semantic      │ │ • Synced by     │
│                 │ │   retrieval     │ │   ingestion job │
└─────────────────┘ └─────────────────┘ └─────────────────┘
```

## Component Descriptions

### User Interface Layer

- **Web Interface**: React chat interface built with Next.js
- **CloudFront CDN**: Content delivery with HTTPS and caching. It sends `/api`
  and `/api/*` to API Gateway and everything else to the website bucket
- **S3 Static Hosting**: Storage for web application assets, reachable only
  through CloudFront Origin Access Control

### API Layer

- **API Gateway**: REST API with a Cognito authorizer and throttling
- **Cognito Authentication**: User pool that issues the ID and access tokens
- **Lambda Function**: Node.js 24 function that calls AgentCore Runtime over
  HTTPS with the user's Cognito access token. It has no Bedrock or AgentCore IAM
  permissions.

### AgentCore Layer

- **AgentCore Runtime**: Direct code deployment. CDK bundles the agent and its
  Linux arm64 dependencies into a zip on the deploy host with `uv`, and
  AgentCore runs it on the managed `PYTHON_3_13` runtime with the entry point
  `opentelemetry-instrument main.py`. AgentCore patches the Python runtime. The
  runtime provides:
  - Automatic scaling based on demand
  - Session isolation per user
  - Lifecycle management (idle timeout, max lifetime)
  - Validation of the user's Cognito access token
- **AgentCore Memory**: Persistent memory with:
  - Short-term memory (STM): the agent lists the session's recent turns
    (`ListEvents`) and passes the last five exchanges (ten messages) as prior
    messages
  - Long-term memory (LTM): facts, preferences and session summaries extracted
    in the background; the agent searches facts and preferences
    (`RetrieveMemoryRecords`) and adds up to five records, taken in turn from
    facts and preferences
  - Every namespace includes the user's ID (`/actors/{actorId}/...`). The
    runtime role may search only the facts and preferences namespaces, for any
    actor; the agent limits each search to the caller's ID, taken from the
    verified access token
- **Bedrock Foundation Model**: Claude Sonnet 5.5 through the
  `us.anthropic.claude-sonnet-5-5` cross-Region inference profile (override with
  `AGENTCORE_MODEL_ID`; outside US Regions, use a matching or `global.` profile)

### Data Storage Layer

- **Managed knowledge base**: An Amazon Bedrock knowledge base of type `MANAGED`
  in the `AgentCoreKnowledgeBaseStack` stack. Bedrock runs the embedding model,
  the vector store and search. The vector store is encrypted with the sample's
  customer managed KMS key. The agent calls `Retrieve` with
  `managedSearchConfiguration` for semantic retrieval.
- **S3 Document Storage**: The knowledge base's data source, read through the
  managed S3 connector.
- **DynamoDB**: the `AgentCore-Sessions` table, where the chat Lambda records
  which user owns each chat session. It stores only `sessionId`, `userId` and
  `timestamp`, and has no index. Conversation turns live in AgentCore Memory.

## Stacks

`infrastructure/bin/app.ts` defines these stacks, deployed in this order by
`scripts/deploy.sh`:

| Stack                           | What it holds                                                       |
| ------------------------------- | ------------------------------------------------------------------- |
| `AgentCoreSharedResourcesStack` | Common Lambda layer                                                 |
| `AgentCoreStorageStack`         | Customer managed KMS key and the S3 access logs bucket              |
| `AgentCoreCognitoStack`         | User pool, app client and the initial user                          |
| `AgentCoreDatabaseStack`        | DynamoDB table `AgentCore-Sessions`                                 |
| `AgentCoreKnowledgeBaseStack`   | Managed knowledge base, its S3 document bucket and data source      |
| `AgentCoreMemoryStack`          | AgentCore Memory and its strategies                                 |
| `AgentCoreRuntimeStack`         | AgentCore Runtime, the agent package and the Bedrock Guardrail      |
| `AgentCoreApiStack`             | API Gateway and the chat Lambda                                     |
| `AgentCoreMonitoringStack`      | CloudWatch dashboard, alarms and the alert SNS topic                |
| `AgentCoreWebConsoleStack`      | Website bucket, CloudFront distribution and the web console's files |

Nothing in the sample runs in a VPC.

## Authentication Flow

### 🔓 Public Access (No Authentication Required)

- Static web assets (HTML, JavaScript, CSS)
- Login page and application shell
- Health check (`GET /v1/api/health`)

### 🔒 Protected Access (Cognito Tokens Required)

- Chat (`POST /v1/api/chat/invoke`): ID token and access token
- Authenticated health check (`GET /v1/api/auth-health`): ID token
- AgentCore Runtime invocation: access token

### Authentication Sequence

1. User accesses CloudFront URL → Receives static web application
2. User enters credentials → Cognito returns an ID token and an access token
3. The web application keeps the tokens in the browser
4. API requests send the ID token in `Authorization: Bearer <ID token>` and the
   access token in `X-AgentCore-Token`
5. The API Gateway Cognito authorizer validates the ID token
6. Lambda calls AgentCore Runtime with the access token, and the runtime
   validates it

## AgentCore Memory Architecture

AgentCore Memory provides both short-term and long-term memory capabilities:

```
┌─────────────────────────────────────────────────────────────────┐
│                    AgentCore Memory                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              Short-Term Memory (STM)                     │   │
│  │  • Conversation history within session                   │   │
│  │  • 90-day expiration (configurable)                     │   │
│  │  • Immediate storage via CreateEvent API                │   │
│  └─────────────────────────────────────────────────────────┘   │
│                              │                                   │
│                              ▼                                   │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              Long-Term Memory (LTM)                      │   │
│  │  Extraction Strategies:                                  │   │
│  │  • Semantic: Facts and concepts                         │   │
│  │  • User Preference: Personalization data                │   │
│  │  • Summarization: Conversation compression              │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

## Data Flow

1. **User Access**: User navigates to CloudFront URL
2. **Authentication**: User authenticates with Cognito and receives an ID token
   and an access token
3. **Chat Request**: User sends message through web interface
4. **API Call**: Request routed through CloudFront → API Gateway
5. **Token Validation**: API Gateway validates the ID token with Cognito
6. **Runtime Invocation**: Lambda calls AgentCore Runtime with the user's access
   token
7. **Memory Retrieval**: Agent retrieves conversation history and relevant
   memories
8. **Knowledge Search**: Agent calls `Retrieve` on the managed knowledge base
9. **Response Generation**: Claude Sonnet 5.5 generates the response with that
   context
10. **Memory Storage**: Interaction stored in AgentCore Memory, unless the
    guardrail blocked the message or the reply
11. **Return Response**: Lambda records the session's owner in DynamoDB and
    returns the response and the `sessionId` to the user. If the agent refused
    or failed, including when the runtime call returned an HTTP error or a reply
    that isn't JSON, it returns 502. Any other internal error, such as DynamoDB
    being unavailable, returns 500. The session is recorded only when the agent
    answers

## AWS Service Mapping

| Component         | AWS Service                           | Purpose                                                           |
| ----------------- | ------------------------------------- | ----------------------------------------------------------------- |
| Web Interface     | S3 + CloudFront                       | Static website hosting and CDN                                    |
| Authentication    | Amazon Cognito                        | User management and token issuance                                |
| API Management    | API Gateway                           | REST API with Cognito authorizer and throttling                   |
| Compute           | AWS Lambda                            | Calls AgentCore Runtime with the user's token                     |
| Agent Runtime     | AgentCore Runtime                     | Direct code deployment on Python 3.13                             |
| Agent Memory      | AgentCore Memory                      | Short-term and long-term memory                                   |
| AI Model          | Amazon Bedrock                        | Claude Sonnet 5.5 through a cross-Region inference profile        |
| Knowledge Base    | Amazon Bedrock managed knowledge base | Managed embeddings, vector store and semantic retrieval           |
| Document Storage  | Amazon S3                             | Knowledge base data source                                        |
| Session Ownership | Amazon DynamoDB                       | Which user owns each chat session                                 |
| Tracing and Logs  | AWS X-Ray, Amazon CloudWatch          | Traces (Transaction Search), AgentCore usage, API and Lambda logs |

## Security Features

### Authentication & Authorization

- **Cognito User Pool**: User authentication with a 12-character minimum
  password. Self sign-up is off; only an administrator creates users.
- **Two tokens**: The ID token authorizes the API Gateway call; the access token
  authorizes the AgentCore Runtime call.
- **AgentCore Cognito Integration**: The runtime validates the user's access
  token itself
- **Session Isolation**: Each user has isolated agent sessions

### Data Protection

- **Encryption at Rest**: One customer managed KMS key, with rotation, for the
  knowledge base and website buckets, the managed vector store, AgentCore
  Memory, the DynamoDB table, the log groups the stacks create, the initial-user
  secret and the alert SNS topic. The access logs bucket uses SSE-S3, because S3
  server access log delivery to a bucket supports SSE-S3 only
  ([S3 User Guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ServerLogs.html)).
  The account-wide `aws/spans` log group and the log groups of CDK's S3
  auto-delete Lambda functions are not encrypted with the sample's key and have
  no retention.
- **Encryption in Transit**: Buckets deny non-TLS requests; CloudFront serves
  HTTPS only
- **CloudFront OAC**: Origin Access Control for the website bucket

### Access Control

- **IAM Least Privilege**: Each role grants only what its function uses: the
  configured model, this knowledge base, this memory, this key and this table.
  The named exceptions are AWS managed policies (`AWSLambdaBasicExecutionRole`
  on every Lambda function's role, `AmazonAPIGatewayPushToCloudWatchLogs` on API
  Gateway's logging role), the AgentCore Runtime construct's workload token and
  log grants, which Deny statements confine to this runtime, and X-Ray and
  CloudWatch metrics actions, which don't support resource scoping. A unit test
  fails on any other type-wide or account-wide grant and on any other managed
  policy. See [Security](SECURITY.md).
- **Service Role Trust**: The runtime, memory and knowledge base roles trust
  their service with `aws:SourceAccount` and `aws:SourceArn` conditions
- **No Hardcoded Credentials**: The initial user's password is in Secrets
  Manager

## Cost Considerations

This page gives no dollar figures; price your expected usage with the
[AWS Pricing Calculator](https://calculator.aws).

| Billed while deployed           | Billed by use                                          |
| ------------------------------- | ------------------------------------------------------ |
| KMS key                         | Amazon Bedrock model tokens                            |
| Secrets Manager secret          | Managed knowledge base (ingestion, storage, retrieval) |
| CloudWatch dashboard and alarms | AgentCore Runtime and Memory                           |
|                                 | Lambda, API Gateway, DynamoDB, S3, CloudFront          |
|                                 | X-Ray spans and CloudWatch Logs                        |

See [Cleanup](../README.md#cleanup) when you finish.

## Scalability Features

- **Serverless Architecture**: Automatically scales based on demand
- **AgentCore Auto-Scaling**: Runtime scales sessions automatically
- **CloudFront**: Caches static assets at edge locations
- **Managed Services**: All components are managed AWS services

---

_This architecture is a starting point for conversational AI samples on Amazon
Bedrock AgentCore. It is sample code for non-production use._
