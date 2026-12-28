# Knowledge Base Example Documents

This folder contains example documents that you can upload to your Bedrock
AgentCore knowledge base for testing and demonstration purposes.

## What's Included

- **bedrock-agentcore-guide.md** - Guide to Amazon Bedrock AgentCore and its
  components
- **getting-started.md** - User guide for interacting with the AI assistant
- **test-kb-document.md** - Test document with specific facts to verify
  knowledge base retrieval

## Quick Upload

Use the upload script for the easiest experience:

```bash
# Upload examples and wait for sync to complete
./scripts/upload-documents.sh --examples --wait
```

`--wait` waits for up to 10 minutes, and exits 1 if the sync fails, stops or is
still running after that.

## Manual Upload

If you prefer to upload manually, set `AWS_REGION` in the shell to your deploy
Region first; the commands below pass it:

```bash
# Get the bucket name
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)

# Upload the example documents
aws s3 cp docs/knowledge-base-examples/ "s3://$BUCKET_NAME/" --recursive --no-follow-symlinks \
  --exclude "README.md" --region "$AWS_REGION"

# Get IDs for syncing
KB_ID=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseId \
  --query 'Parameter.Value' --output text)
DS_ID=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/DataSourceId \
  --query 'Parameter.Value' --output text)

# Trigger sync
aws bedrock-agent start-ingestion-job --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" \
  --data-source-id "$DS_ID"
```

## Verify Sync Status

Check if the ingestion job completed:

```bash
aws bedrock-agent list-ingestion-jobs --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" \
  --data-source-id "$DS_ID" \
  --max-results 5
```

Wait for the status to show `COMPLETE` before testing. A sync takes a few
minutes.

## Testing

Once synced, test the knowledge base by asking questions like:

- "What is the project ID and lead engineer of Phoenix Rising?" (from
  test-kb-document.md)
- "What memory strategies does AgentCore support?" (from
  bedrock-agentcore-guide.md)
- "What are some good practices for asking the assistant questions?" (from
  getting-started.md)

The [sample README](../../README.md#sample-prompts) has more prompts, including
ones that test conversation and long-term memory.

## Technical Details

The knowledge base uses:

- **Knowledge Base**: Amazon Bedrock managed knowledge base (`Type: MANAGED`),
  with the vector store encrypted by the sample's KMS key
- **Embedding Model**: Managed embedding model, run by Bedrock
- **Data Source**: The S3 bucket, through the managed S3 connector
- **Search**: Semantic retrieval (the agent calls `Retrieve` with
  `managedSearchConfiguration`)

## Adding Your Own Documents

You can add your own documents to the knowledge base:

1. Upload PDF, TXT, MD, HTML or DOCX files to the S3 bucket
2. Trigger sync with `./scripts/upload-documents.sh --sync-only --wait`
3. Wait for ingestion to complete
4. Test by asking questions about your content

The knowledge base doesn't index new files on its own: run a sync after every
upload. The agent uses semantic search to find relevant information from all
synced documents.
