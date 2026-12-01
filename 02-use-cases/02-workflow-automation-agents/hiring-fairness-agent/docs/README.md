# Hiring Fairness Agent — Documentation

The Hiring Fairness Agent is a candidate-screening agent built on Amazon Bedrock AgentCore, wrapped in an audit workflow that measures data bias before the agent decides, measures agent bias with the SageMaker Clarify metrics as an AgentCore code-based evaluator, and blocks promotion with a fairness gate. It demonstrates fairness controls; it is not a hiring tool.

## Where to Start

| Your goal | Start here |
|-----------|-----------|
| Deploy and run the audit | [README Quick Start](../README.md#quick-start) |
| Understand the metrics | [README Fairness Metrics](../README.md#fairness-metrics) |
| Understand how it works | [Architecture](ARCHITECTURE.md) |
| Look up a setting or script option | [Configuration Reference](CONFIGURATION.md) |
| Deploy step-by-step, develop locally, troubleshoot | [Deployment Guide](deployment.md) |

## Prerequisites

- AWS account with Bedrock model access (Claude Sonnet 4.6)
- AgentCore CLI 1.0.2 (`npm install -g @aws/agentcore@1.0.2`; verify with `agentcore --version`)
- AWS CDK CLI, Node.js 20+
- Docker or Finch (for the Clarify Lambda image)
- Python 3.12+ with uv
- AWS CLI v2 configured

## Documentation Index

| Document | Description |
|----------|-------------|
| [Architecture](ARCHITECTURE.md) | Components, evaluation sessions, data flows, design decisions |
| [Deployment Guide](deployment.md) | Deploy, verify, local development, troubleshooting, teardown |
| [Configuration Reference](CONFIGURATION.md) | Env vars, gate, requisitions, evaluators, script options |
| [Diagram source](diagrams/architecture.py) | Regenerates `architecture.png` |
