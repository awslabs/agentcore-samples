# Gemini Harness (AgentCore CLI)

Run an [AgentCore Harness](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
on a **Google Gemini** model, built entirely with the AgentCore CLI.

![Gemini harness demo](images/gemini-harness.gif)

| Item              | Detail                                                       |
|:------------------|:-------------------------------------------------------------|
| Type              | Feature sample                                               |
| Agent             | General-purpose assistant (Harness — no orchestration code)  |
| Model provider    | Google Gemini (`gemini-2.5-flash`)                           |
| CLI               | `@aws/agentcore@^1.3.0` (1.3.0 or later 1.x) |
| Complexity        | Beginner                                                     |

A harness is a config-based managed agent loop: you declare the model and the
service runs it in an isolated microVM. Gemini is a non-Bedrock provider, so its
API key lives in **AgentCore Identity** (token vault) and the harness references
the credential by name. The key never sits in the harness config.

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
- A **Google Gemini API key** (Google AI Studio). Read it with a hidden prompt so
  it does not land in your shell history:
  ```bash
  read -rs GEMINI_API_KEY && export GEMINI_API_KEY
  ```

## Steps

### 1. Create an empty project

```bash
agentcore create --name geminiharness
cd geminiharness
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

`create` without `--template` gives you an empty project with no code-based agent,
just the structure a harness needs. (Don't pass `--skip-install`: the CDK
toolchain must be installed or `deploy` fails its TypeScript build.)

### 2. Store the Gemini key

```bash
printf '%s' "$GEMINI_API_KEY" | agentcore add credentials api-key --name my-gemini-key --api-key -
```

`--api-key -` reads the key from stdin (`file://path` also works; inline values are
rejected). The CLI keeps it encrypted in `agentcore/.env.local`, which is
gitignored, and `agentcore deploy` creates the token-vault API-key credential
provider from it.

### 3. Add the harness

Reference the credential by name in `--model`:

```bash
agentcore add harness \
  --name gemini_harness \
  --model '{"provider":"gemini","modelId":"gemini-2.5-flash","apiKeyCredentialName":"my-gemini-key"}' \
  --memory '{"mode":"disabled"}'
```

This writes `app/gemini_harness/harness.yaml` with a `geminiModelConfig` model
and `memory: { disabled: {} }`, plus `app/gemini_harness/system-prompt.md`.

### 4. Deploy and invoke

On the first deploy, the CLI creates the `default` target in
`agentcore/aws-targets.json` from your current AWS account and region.

```bash
agentcore deploy

agentcore invoke \
  --harness gemini_harness \
  --session-id "$(uuidgen)" \
  --prompt "What model are you and who trained you?"
```

Expected reply: *"I am a large language model, trained by Google."* — confirming
the harness routes to Gemini. Reuse the same `--session-id` to continue a
conversation in the same microVM.

Check resources any time:

```bash
agentcore status
```

## Clean up

```bash
agentcore remove harness --name gemini_harness
agentcore remove credential --name my-gemini-key
agentcore deploy --yes
```

With nothing left in the project, `deploy --yes` deletes the project's stack and
the credential provider it created. Run it only in this sample project.

> Deleting a harness reserves its name for a while (minutes–hours). To redeploy
> sooner, use a new harness name.

## Demo

The GIF above (`images/gemini-harness.gif`) shows `demo.sh` running the full flow
end to end. To run it yourself:

```bash
./demo.sh                 # prompts for the Gemini key if not already set
STEP_PAUSE=2 ./demo.sh    # slower, for recording
```

## Notes

- Last verified end-to-end on `1.0.0-preview.12`; not yet re-verified on `1.3.0` (deploy + live Gemini invoke).
- The CLI's harness supports `bedrock`, `open_ai`, `gemini`, and `lite_llm` as model
  providers. For the OpenAI-compatible Mantle endpoint and LiteLLM routing,
  see [11-mantle](../11-mantle) and [12-litellm-mantle](../12-litellm-mantle).

## References

- [Harness — dev guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
- [Configure agents and models](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness-config-and-models.html)
- [AgentCore CLI](https://github.com/aws/agentcore-cli)
