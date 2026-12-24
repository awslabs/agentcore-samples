# AWS Guidance Publication - Bedrock AgentCore Template

## Guidance Overview

### Title

Building Conversational AI Applications with Amazon Bedrock AgentCore

### Short Description

An AWS CDK sample, for non-production use, that deploys a conversational AI
application on Amazon Bedrock AgentCore with Memory, a managed Bedrock knowledge
base and a web interface.

### Long Description

This guidance provides sample code for building and deploying conversational AI
applications on AWS using Amazon Bedrock AgentCore. It demonstrates how to
deploy a Strands SDK agent to AgentCore Runtime as direct code, implement
long-term memory with built-in extraction strategies, integrate a managed
Bedrock knowledge base for retrieval-augmented generation (RAG), and deploy a
web interface with Cognito authentication. It follows AWS best practices for
security, scalability and operational excellence, and is meant for proofs of
concept and learning. Work with your security and legal teams before any
production use.

## Target Audience

### Primary Audience

- Solutions Architects designing conversational AI solutions
- Developers building AI-powered applications
- DevOps engineers deploying AI infrastructure

### Secondary Audience

- Technical decision makers evaluating AI solutions
- Product managers planning AI features
- Enterprise architects designing AI platforms

## Business Value

### Problem Statement

Organizations want to build conversational AI applications that can answer
questions using their proprietary data and maintain context across
conversations, but face challenges with:

- Complex integration of multiple AWS AI services
- Implementing persistent memory for conversation context
- Setting up embeddings and vector search for knowledge retrieval
- Deploying auto-scaling infrastructure
- Ensuring security and compliance requirements

### Solution Benefits

- **Faster Start**: Deploy a working conversational AI sample in under an hour
- **Reduced Development Costs**: Pre-built infrastructure and integration
  patterns eliminate custom development
- **Enhanced User Experience**: Built-in memory enables personalized,
  context-aware conversations
- **Auto-Scaling**: AgentCore Runtime automatically scales with demand
- **Session Isolation**: Each user gets isolated sessions for security and
  privacy
- **Maintainability**: Infrastructure as Code enables version control and
  reproducible deployments

### Use Cases

1. **Enterprise Knowledge Management**: Internal chatbot with long-term memory
   for employee knowledge base queries
2. **Customer Support**: AI-powered customer service with conversation history
   and company documentation
3. **Document Analysis**: Conversational interface for searching and analyzing
   documents with context retention
4. **Technical Documentation**: Interactive assistant for product documentation
   with user preference learning
5. **Compliance and Policy**: Q&A system for regulatory and policy documents
   with audit trails

## Architecture

### Architecture Diagram

See [ARCHITECTURE.md](./ARCHITECTURE.md) for detailed architecture diagrams.

### Core Components

- **Amazon Bedrock AgentCore Runtime**: Strands SDK agent deployed as direct
  code on the managed Python 3.13 runtime, using Claude Sonnet 5.5
- **Amazon Bedrock AgentCore Memory**: Short-term and long-term memory with
  extraction strategies
- **Amazon Bedrock Knowledge Base**: Managed knowledge base (`Type: MANAGED`);
  Bedrock runs the embedding model, vector store and search
- **AWS Lambda**: Serverless compute for API handlers
- **Amazon API Gateway**: RESTful API with authentication
- **AWS Cognito**: User authentication and authorization (integrated with
  AgentCore)
- **Amazon S3**: Document storage and static website hosting
- **Amazon CloudFront**: Content delivery network for web interface
- **Amazon DynamoDB**: Session ownership table
- **AWS KMS**: One customer managed key for the data stores, logs, secret and
  SNS topic
- **AWS X-Ray and Amazon CloudWatch**: Traces (through Transaction Search) and
  logs

### Technology Stack

- **Infrastructure**: AWS CDK (TypeScript) with AgentCore Alpha constructs
- **Agent Framework**: Strands Agents SDK (Python)
- **Backend**: Node.js 24 (`nodejs24.x`), AWS SDK v3
- **Frontend**: Next.js, React, TypeScript
- **AI/ML**: Amazon Bedrock (Claude Sonnet 5.5 through the
  `us.anthropic.claude-sonnet-5-5` inference profile)
- **Retrieval**: Amazon Bedrock managed knowledge base
- **Memory**: AgentCore Memory with built-in strategies

### AgentCore Components

#### AgentCore Runtime

The Runtime hosts the agent as direct code: CDK bundles a zip of the agent and
its Linux arm64 dependencies with `uv`, and AgentCore runs it on the
`PYTHON_3_13` runtime, which AgentCore patches. The Runtime:

- Auto-scales based on demand
- Provides session isolation per user
- Supports framework-agnostic agent implementations
- Validates the user's Cognito access token

#### AgentCore Memory

The Memory service provides:

- **Short-term Memory (STM)**: Conversation context within sessions
- **Long-term Memory (LTM)**: Persistent facts, preferences, and summaries
- **Built-in Extraction Strategies**:
  - Semantic: Extracts facts and concepts
  - User Preference: Learns user preferences
  - Summarization: Compresses conversation history

## Prerequisites

### AWS Account Requirements

- AWS Account with Bedrock access enabled
- Bedrock model access for Claude Sonnet 5.5
- AgentCore service access (may require allowlisting)
- Service quotas sufficient for deployment (see
  [DEPLOYMENT.md](./DEPLOYMENT.md))
- CloudWatch Transaction Search enabled in the account and Region
  (`./scripts/enable-transaction-search.sh`), or deploy with
  `ENABLE_TRACING=false`

### Technical Prerequisites

- Node.js 24.8.0 or later
- npm 10.0.0 or later
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which packages
  the agent's Python dependencies for Linux arm64 (Docker is not needed)
- jq, used by the deployment scripts
- AWS CLI v2 configured with appropriate credentials

### Knowledge Requirements

- Basic understanding of AWS services
- Familiarity with Infrastructure as Code concepts
- Basic knowledge of TypeScript/JavaScript
- Basic knowledge of Python (for agent customization)
- Understanding of REST APIs

## Deployment

### Deployment Time

- **Initial Setup**: 5-10 minutes
- **Infrastructure Deployment**: 30-40 minutes for a first deploy (the managed
  knowledge base takes about 20)
- **Total Time**: 40-50 minutes

### Deployment Steps

See [DEPLOYMENT.md](./DEPLOYMENT.md) for detailed deployment instructions.

**Quick Start:**

```bash
# 1. Clone repository
git clone https://github.com/awslabs/agentcore-samples.git
cd agentcore-samples/04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent
./scripts/check-prerequisites.sh

# 2. Turn on CloudWatch Transaction Search (once per account and Region)
./scripts/enable-transaction-search.sh

# 3. Deploy (installs dependencies, builds the web console, bootstraps CDK, deploys every stack)
./scripts/deploy.sh

# 4. Upload documents and sync the knowledge base
./scripts/upload-documents.sh --examples --wait

# 5. Access web interface
# URL provided in deployment outputs
```

### Deployment Validation

- Health check endpoint returns 200 OK
- Cognito user pool created with admin user
- CloudFront distribution serving web interface
- AgentCore Runtime deployed and healthy
- AgentCore Memory configured with extraction strategies
- Managed knowledge base deployed and synced with the uploaded documents
- API Gateway endpoints accessible

## Cost Estimation

This guidance gives no dollar figures. Price your expected usage with the
[AWS Pricing Calculator](https://calculator.aws).

### Billed While Deployed

- NAT gateway (one gateway, plus data processed)
- KMS key (one customer managed key, plus requests)
- CloudWatch dashboard and alarms

### Billed by Use

- Amazon Bedrock model tokens (Claude Sonnet 5.5 input and output tokens), the
  largest cost for an active demo
- Managed knowledge base (ingestion, storage and retrieval)
- AgentCore Runtime and Memory
- AWS Lambda, Amazon API Gateway, Amazon DynamoDB, Amazon S3, Amazon CloudFront
- X-Ray spans (indexed by Transaction Search) and CloudWatch Logs

### Cost Optimization Strategies

- Configure appropriate memory expiration (default 90 days)
- Use CloudFront caching to reduce origin requests
- Keep Cognito self sign-up off so strangers cannot run up model costs
- Use S3 Intelligent-Tiering for document storage
- Run `cdk destroy --all` when you finish

## Security

### Security Features

- **Authentication**: AWS Cognito with native AgentCore integration
- **Session Isolation**: Each user gets isolated agent sessions
- **Authorization**: IAM roles scoped to the sample's own resources; the chat
  Lambda has no Bedrock or AgentCore permissions, and a unit test fails on
  wildcard grants
- **Encryption at Rest**: One customer managed KMS key, with rotation, for the
  S3 data buckets, the managed vector store, AgentCore Memory, both DynamoDB
  tables, every log group, the initial-user secret and the alert SNS topic; the
  access logs bucket uses SSE-S3, which S3 log delivery requires
- **Encryption in Transit**: TLS 1.2+ for all communications
- **Memory Encryption**: AgentCore Memory encrypted with customer-managed KMS
  key
- **Network Security**: VPC isolation for sensitive resources
- **Audit Logging**: S3 server access logs, API Gateway access logs (full
  request/response logging off), runtime and Lambda logs, X-Ray traces
- **Self Sign-up**: Off; only an administrator creates users

### Compliance Considerations

This is sample code and does not by itself make a deployment compliant. The
controls relate to:

- **GDPR**: Data residency controls, encryption, audit trails, memory expiration
- **HIPAA**: Encryption, access controls, audit logging (requires BAA)
- **SOC 2**: Comprehensive logging and monitoring
- **PCI DSS**: Encryption and access controls for sensitive data

### Security Best Practices

- Enable MFA for all user accounts
- Rotate credentials regularly
- Review IAM policies periodically
- Enable CloudTrail for audit logging
- Implement least privilege access
- Configure appropriate memory retention policies
- Regular security assessments with AWS Security Hub

See [SECURITY.md](./SECURITY.md) for detailed security implementation.

## Operations

### Monitoring and Observability

- **CloudWatch Metrics**: Lambda performance, API Gateway requests, AgentCore
  invocations
- **CloudWatch Logs**: Runtime application and usage logs in
  `/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent`, agent output in
  `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`, API and Lambda logs;
  one-week retention (network log group one month)
- **CloudWatch Alarms**: Automated alerting for critical issues
- **AWS X-Ray**: Agent traces, on by default, viewed through CloudWatch
  Transaction Search
- **AgentCore Metrics**: Runtime health, session counts, memory usage

### Maintenance Requirements

- **Regular Updates**: Keep dependencies and CDK versions current
- **Security Patches**: AgentCore patches the Python runtime; keep the agent's
  own dependencies current
- **Backup Strategy**: S3 versioning for documents, Memory retention policies
- **Disaster Recovery**: Multi-region deployment for critical workloads

### Troubleshooting

See [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) for common issues and solutions.

## Testing

### Testing Strategy

- **Unit Tests**: Component-level testing
- **Integration Tests**: API endpoint testing
- **Security Tests**: Authentication and authorization validation
- **Performance Tests**: Load testing for scalability

### Test Coverage

- Authentication flows with Cognito
- API endpoints
- AgentCore Runtime invocation
- Memory persistence and retrieval
- Knowledge Base queries
- Error handling

## Customization

### Configuration Options

- **Model Selection**: Set `AGENTCORE_MODEL_ID` (Claude Sonnet 5.5 default)
- **Memory Strategies**: Configure extraction strategies for long-term memory
- **Knowledge Base**: Upload your own documents to the S3 data source
- **Authentication**: Customize Cognito user pool settings
- **API**: Add custom endpoints and integrations
- **UI**: Customize web interface branding and features

### Agent Customization

The agent code is in `infrastructure/agent/` and uses the Strands SDK:

- `src/agent.py`: Main agent definition with tools
- `src/memory.py`: Memory manager for STM/LTM integration
- `src/tools/`: Custom tools for the agent
- `requirements.txt`: Python dependencies; each needs a Linux arm64 wheel, and
  the zipped package must stay under 250 MB

### Extension Points

- Add custom tools to the Strands agent
- Implement custom memory extraction strategies
- Integrate additional AWS services (SageMaker, Comprehend, etc.)
- Implement custom authentication providers
- Add monitoring and alerting integrations
- Extend Knowledge Base with additional data sources

## Support and Resources

### Documentation

- [README.md](../README.md) - Project overview and quick start
- [ARCHITECTURE.md](./ARCHITECTURE.md) - Detailed architecture
- [DEPLOYMENT.md](./DEPLOYMENT.md) - Deployment guide
- [API_USAGE.md](./API_USAGE.md) - API reference
- [SECURITY.md](./SECURITY.md) - Security implementation
- [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) - Common issues

### AWS Resources

- [Amazon Bedrock AgentCore Documentation](https://docs.aws.amazon.com/bedrock-agentcore/)
- [AgentCore CDK Alpha](https://docs.aws.amazon.com/cdk/api/v2/python/aws_cdk.aws_bedrock_agentcore_alpha/)
- [Strands Agents SDK](https://strandsagents.com/)
- [AgentCore Samples](https://github.com/awslabs/amazon-bedrock-agentcore-samples)
- [AWS CDK Documentation](https://docs.aws.amazon.com/cdk/)
- [Amazon Bedrock Knowledge Bases Documentation](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base.html)
- [AWS Cognito Documentation](https://docs.aws.amazon.com/cognito/)

### Community and Support

- GitHub Issues for bug reports and feature requests
- AWS re:Post for community discussions

## License

This project is licensed under the Apache License 2.0. See the
[LICENSE](../LICENSE) file for details.

## Contributing

Contributions are welcome! Please see the contributing guidelines in the
repository.

## Changelog

See the repository's commit history for changes.

## Authors

AWS Professional Services

## Version

2.0.0 - AgentCore Migration

## Tags

`amazon-bedrock`, `agentcore`, `conversational-ai`, `knowledge-base`, `rag`,
`aws-cdk`, `serverless`, `chatbot`, `ai-ml`, `generative-ai`, `claude`,
`strands-agents`, `memory`

## Related Guidance

- AWS Well-Architected Framework
- Serverless Application Lens
- Machine Learning Lens
- Security Pillar

## Feedback

We welcome feedback on this guidance. Please submit issues or suggestions
through the repository's issue tracker.
