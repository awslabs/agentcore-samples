# Model Configuration Guide

This guide explains how to configure different foundation models with your
Bedrock AgentCore Template, including cross-Region inference profiles.

## Default Configuration

This template uses **Claude Sonnet 5.5** through a **cross-Region inference
profile**:

```bash
# Default when AGENTCORE_MODEL_ID is not set (infrastructure/bin/app.ts)
AGENTCORE_MODEL_ID=us.anthropic.claude-sonnet-5-5
```

The CDK app passes the model ID to the AgentCore Runtime and uses it to scope
the runtime role's model permissions.

### Cross-Region Inference Profiles

Cross-Region inference profiles provide:

- **Higher availability** - Bedrock routes each request to one of the profile's
  Regions
- **Higher throughput** - Requests can use capacity in more than one Region
- **Simple configuration** - One ID covers every Region in the profile

## Supported Models

### Anthropic Claude Models

| Model             | ID                                                                                                   | Status in this sample                            |
| ----------------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| Claude Sonnet 5.5 | `us.anthropic.claude-sonnet-5-5`                                                                     | Default                                          |
| Claude Sonnet 4.5 | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` or `global.anthropic.claude-sonnet-4-5-20250929-v1:0` | LEGACY; plan to move off it                      |
| Claude Sonnet 4   | `anthropic.claude-sonnet-4-20250514-v1:0`                                                            | Retired; requests fail with an end-of-life error |

Model lifecycles change. Check what is active in your Region before choosing a
model:

```bash
aws bedrock list-foundation-models --region "$AWS_REGION" --by-provider anthropic \
  --query 'modelSummaries[].{ModelId:modelId,Status:modelLifecycle.status}' \
  --output table
```

Set `AWS_REGION` in the shell to your deploy Region first; the `aws` commands in
this guide pass it.

For the complete list, visit the
[AWS Bedrock Model Catalog](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html).

## Changing the Model

Set `AGENTCORE_MODEL_ID` before deploying, either in `infrastructure/.env`:

```bash
AGENTCORE_MODEL_ID=<inference profile ID or model ID>
```

and then redeploy with `./scripts/deploy.sh`, or on the deploy's command line:

```bash
AGENTCORE_MODEL_ID=<inference profile ID or model ID> ./scripts/deploy.sh
```

A plain assignment in the shell (without `export`) followed by a separate
`./scripts/deploy.sh` doesn't reach the deploy.

You can pass an inference profile ID (with a `us.`, `eu.`, `apac.`, `global.`,
`us-gov.`, `jp.`, `au.` or `ca.` prefix) or a direct model ID (any other ID). It
must be offered in the deploy Region; see
[Regional Availability](#regional-availability). The choice changes the IAM
permissions the runtime gets; see [IAM Permissions](#iam-permissions).

## Regional Availability

### Cross-Region Profile Coverage

| Profile Prefix | Routes to                              |
| -------------- | -------------------------------------- |
| `us.*`         | Regions in the United States           |
| `eu.*`         | Regions in Europe                      |
| `apac.*`       | Regions in Asia Pacific                |
| `global.*`     | Supported commercial Regions worldwide |

The exact Regions differ per profile. See
[Cross-Region Inference](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)
or run
`aws bedrock get-inference-profile --region "$AWS_REGION" --inference-profile-identifier <profile id>`.

### Model and deploy Region

An inference profile exists only in its source Regions, which can include
Regions outside its prefix's geography (some `us.` profiles also run from
`ca-central-1`). Before deploying, `deploy.sh` checks `AGENTCORE_MODEL_ID`:

- An ID with one of the prefixes `us.`, `eu.`, `apac.`, `global.`, `us-gov.`,
  `jp.`, `au.` or `ca.` is an inference profile. It must exist in the deploy
  Region (`get-inference-profile`).
- Any other ID is a model. It must exist in the deploy Region
  (`get-foundation-model`) and support on-demand invocation. A model offered
  only through inference profiles (for example
  `anthropic.claude-sonnet-4-5-20250929-v1:0`) makes `deploy.sh` stop and name a
  profile to use.

If the check fails, `deploy.sh` stops. The default,
`us.anthropic.claude-sonnet-5-5`, isn't offered in `eu-west-1`, for example:
there, set a profile Bedrock offers, such as a `global.` one.

### Model Access Requirements

Before using a model, request access in the Bedrock console:

1. Go to **Amazon Bedrock** → **Model access**
2. Click **Manage model access**
3. Select desired models (e.g., Claude Sonnet 5.5)
4. Click **Request model access**
5. Wait for approval (usually instant)

**Note**: Model access is per-Region. Request access in each deployment Region.

## IAM Permissions

The runtime role may invoke only the configured model:

- **Inference profile ID** (`us.`, `eu.`, `apac.`, `global.`, `us-gov.`, `jp.`,
  `au.` or `ca.` prefix): `inference-profile/<profile id>` in the deploy Region,
  plus `foundation-model/<model id>` in any Region (`*`), because the profile
  can route to any of its Regions.
- **Direct model ID** (any other ID): `foundation-model/<model id>` in the
  deploy Region only.

For the default profile, the policy looks like:

```typescript
new iam.PolicyStatement({
  effect: iam.Effect.ALLOW,
  actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
  resources: [
    // The configured inference profile, in the deploy Region
    `arn:aws:bedrock:${region}:${account}:inference-profile/us.anthropic.claude-sonnet-5-5`,
    // The underlying model, in any Region the profile can route to
    'arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5',
  ],
});
```

A unit test fails if a role gets a type-wide grant, so don't widen these to
`foundation-model/*`.

## Troubleshooting

### Common Issues

**Access Denied Error**

- **Cause**: Model access not granted, or the model you are calling is not the
  one in `AGENTCORE_MODEL_ID`
- **Solution**: Request model access in the Bedrock console. To use another
  model, change `AGENTCORE_MODEL_ID` and redeploy so the role's permissions
  follow it.

**Every Chat Fails With "Sorry, something went wrong"**

- **Cause**: If the agent's log says the model "has reached the end of its
  life", the configured model is retired (for example Claude Sonnet 4). The
  console shows only "Sorry, something went wrong"; the end-of-life message is
  in the agent's log. Read it with
  `aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --since 1h --region "$AWS_REGION"`
- **Solution**: Set `AGENTCORE_MODEL_ID` to an active model, or unset it to use
  the default, and redeploy the runtime stack

**Model Not Found Error**

- **Cause**: Wrong model ID or model not available in Region
- **Solution**: Verify model ID spelling and check availability in AWS Console →
  Bedrock → Model catalog

**`deploy.sh` Says the Model Isn't in the Region**

- **Cause**: Bedrock doesn't offer the profile or model in `AGENTCORE_MODEL_ID`
  in the deploy Region (for example the default `us.` profile with `eu-west-1`),
  or the model is offered only through inference profiles
- **Solution**: Set one it offers there, such as a `global.` profile, or the
  profile `deploy.sh` names. See
  [Model and deploy Region](#model-and-deploy-region).

**Slow Response Times**

- **Solution**: Check the request's trace in CloudWatch Transaction Search, or
  use a smaller, faster model

### Checking Model Availability

```bash
# List available models in your Region
aws bedrock list-foundation-models --region "$AWS_REGION" \
  --by-provider anthropic \
  --query 'modelSummaries[].{ModelId:modelId,Status:modelLifecycle.status}' \
  --output table
```

## Best Practices

### Deployments

- ✅ Use cross-Region inference profiles for availability
- ✅ Request model access in all deployment Regions
- ✅ Set up CloudWatch alarms for model invocation errors
- ✅ Test with multiple models to find the best fit
- ✅ Watch model lifecycle status and move off LEGACY models before they retire

### Cost Optimization

- ✅ Use a smaller model for development and testing
- ✅ Monitor token usage in CloudWatch
- ✅ Set up billing alerts for unexpected costs
- ✅ Cache common responses at the application layer

### Security

- ✅ Use IAM roles, never hardcode credentials
- ✅ Apply least privilege to model access
- ✅ Enable CloudTrail for audit logging

## Additional Resources

- [Amazon Bedrock Model Catalog](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html)
- [Cross-Region Inference Documentation](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)
- [Bedrock Pricing](https://aws.amazon.com/bedrock/pricing/)
- [Claude Model Comparison](https://docs.anthropic.com/claude/docs/models-overview)
