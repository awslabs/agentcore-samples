# Test Knowledge Base Document

## Project Code Name: Phoenix Rising

This is a test document to verify knowledge base ingestion for the Bedrock
AgentCore Template.

### Key Information

- **Project Name**: Phoenix Rising
- **Project ID**: PR-2026-001
- **Status**: Active Testing Phase
- **Lead Engineer**: Kiro AI Assistant
- **Deployment Date**: January 29, 2026

### Project Description

Phoenix Rising is a revolutionary AI-powered system designed to demonstrate the
capabilities of Amazon Bedrock AgentCore's knowledge base integration. This
project showcases how documents uploaded to S3 become searchable through vector
embeddings in an Amazon Bedrock managed knowledge base once a sync runs. Syncs
are started by hand, with `./scripts/upload-documents.sh` or from the Amazon
Bedrock console, and take a few minutes.

### Technical Specifications

- **Knowledge Base**: Amazon Bedrock managed knowledge base
- **Embedding Model**: Managed embedding model, run by Bedrock
- **Foundation Model**: Claude Sonnet 5.5
- **Agent Framework**: Strands Agents SDK
- **Storage**: Amazon S3
- **Memory**: AgentCore Memory (STM + LTM)

### Test Verification

If you can read this document, the knowledge base ingestion is working
correctly. The agent should be able to answer questions about:

- The project code name (Phoenix Rising)
- The project ID (PR-2026-001)
- The lead engineer (Kiro AI Assistant)
- The deployment date (January 29, 2026)
- The embedding model (a managed embedding model run by Bedrock)

This document serves as proof that the knowledge base sync and retrieval system
is functioning as expected.

### AgentCore Features

The Bedrock AgentCore Template includes:

- **AgentCore Runtime**: Direct code deployment with auto-scaling
- **AgentCore Memory**: Short-term and long-term memory with semantic extraction
- **Knowledge Base**: RAG using an Amazon Bedrock managed knowledge base
- **Session Isolation**: Each user gets isolated agent sessions
- **Cognito Integration**: Native authentication with AWS Cognito
