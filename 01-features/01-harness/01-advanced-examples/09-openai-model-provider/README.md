# OpenAI Harness (AgentCore CLI)

Run an [AgentCore Harness](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
on an **OpenAI model hosted in Amazon Bedrock** (GPT-OSS), built entirely with
the AgentCore CLI.

![OpenAI GPT-OSS harness demo](images/openai-harness.gif)

| Item              | Detail                                                       |
|:------------------|:-------------------------------------------------------------|
| Type              | Feature sample                                               |
| Agent             | General-purpose assistant (Harness — no orchestration code)  |
| Model provider    | `bedrock` (OpenAI GPT-OSS — `openai.gpt-oss-20b-1:0`)        |
| CLI               | `@aws/agentcore@^1.3.0` (1.3.0 or later 1.x) |
| Complexity        | Beginner                                                     |

OpenAI's GPT-OSS models are served **through Amazon Bedrock**, so the harness
uses the `bedrock` model provider — auth is handled by the harness execution role
(IAM). No OpenAI API key and no credential resource are needed.

> This is the Bedrock-hosted path. The CLI also has a native `open_ai` provider
> (OpenAI's own API, key-based), but for the NY Summit samples all non-Gemini
> models run through Bedrock.

## Prerequisites

- **Node.js 20.12+** and the CLI:
  ```bash
  npm install -g @aws/agentcore@^1.3.0
  node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
    || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
  agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
    || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
  agentcore --version          # 1.3.0 or later
  ```
- **AWS credentials** for a harness preview region: `us-east-1`, `us-west-2`,
  `ap-southeast-2`, or `eu-central-1`.
  ```bash
  export AWS_DEFAULT_REGION=us-west-2
  ```
- **Bedrock model access** enabled for the OpenAI GPT-OSS models in your account.
  Check what's available:
  ```bash
  aws bedrock list-foundation-models --by-provider openai --region us-west-2
  # e.g. openai.gpt-oss-20b-1:0, openai.gpt-oss-120b-1:0
  ```

## Steps

### 1. Create an empty project

```bash
agentcore create --name openaiharness
cd openaiharness
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

`create` without `--template` gives you an empty project with no code-based agent,
just the structure a harness needs. (Don't pass `--skip-install`: the CDK toolchain must be installed
or `deploy` fails its TypeScript build.)

### 2. Add the harness

No credential step — the bedrock provider uses your execution role:

```bash
agentcore add harness \
  --name openai_gptoss \
  --model '{"provider":"bedrock","modelId":"openai.gpt-oss-20b-1:0"}' \
  --memory '{"mode":"disabled"}'
```

This writes `app/openai_gptoss/harness.yaml` with a `bedrockModelConfig` model and
`memory: { disabled: {} }`, plus `app/openai_gptoss/system-prompt.md`.

### 3. Deploy and invoke

On the first deploy, the CLI creates the `default` target in
`agentcore/aws-targets.json` from your current AWS account and region.

```bash
agentcore deploy

agentcore invoke \
  --harness openai_gptoss \
  --session-id "$(uuidgen)" \
  --prompt "What model are you?"
```

Verified reply: *"I'm ChatGPT, a large language model … OpenAI's GPT-4
architecture."* — confirming the harness routes to the OpenAI model. Reuse the
same `--session-id` to continue in the same microVM.

Check resources any time:

```bash
agentcore status
```

## Clean up

```bash
agentcore remove harness --name openai_gptoss
agentcore deploy --yes
```

With nothing left in the project, `deploy --yes` deletes the project's stack and
every resource in it. Run it only in this sample project.

> Deleting a harness reserves its name for a while (minutes–hours). To redeploy
> sooner, use a new harness name.

## Demo

The GIF above (`images/openai-harness.gif`) shows `demo.sh` running the full flow
end to end. To run it yourself:

```bash
./demo.sh                                     # no API key needed (bedrock provider)
MODEL_ID=openai.gpt-oss-120b-1:0 ./demo.sh    # larger model
```

## Notes

- Last verified end-to-end on `1.0.0-preview.12`; not yet re-verified on `1.3.0` (deploy + live invoke,
  `openai.gpt-oss-20b-1:0`, us-west-2).
- Bedrock-hosted models need no API key — the execution role's
  `bedrock:InvokeModel*` permission covers it.
- Swap `modelId` in `--model` to `openai.gpt-oss-120b-1:0` for the larger model.

## References

- [Harness — dev guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
- [Configure agents and models](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness-config-and-models.html)
- [AgentCore CLI](https://github.com/aws/agentcore-cli)
