#!/usr/bin/env bash
# Step 9: keep the Runtime execution role least-privilege. It's the one AWS credential in the session
# microVM. 04_deploy.sh runs this before the first deploy (HARDEN_IAM=0 skips it); in a shared account,
# never deploy without it. It changes agentcore.json and iam/ in the project, nothing in AWS.
#
# For a runtime in a Box, the CDK library already leaves out model, AgentCore Identity and Secrets
# Manager access, and lets the role invoke only its own Box gateway. Box still signs three kinds of
# call with the role: requests to the Box gateway, the agent's Memory calls (which go to AgentCore
# Memory directly), and its decision records and spans for CloudWatch. The Box gateway's own role
# signs the bureau, loan-system and model calls, outside the Box. An agent that escapes its Box could
# use whatever else the execution role may do, so this adds explicit denies through additionalPolicies:
#
#   - iam/runtime-deny.json: no reading of runtime logs or configuration bundles, no deleting of Memory
#     events, and no deleting or rewriting of Memory records; plus guards against model,
#     tool-credential, agent-invocation and API grants (GuardNoDirectApiCalls: no execute-api:Invoke,
#     so the role can't call the bureau or the loan system itself).
#   - iam/runtime-own-resources.json (generated): no log writes outside this runtime's log group, so an
#     escaped agent can't write records into other runtimes' log groups, and no workload access
#     tokens for other agents' workload identities.
#
# Explicit denies win over the CDK library's allows, and the CLI keeps these entries on every build.
# Don't deny the Memory data-plane calls, which Box signs with the role, or logs:PutResourcePolicy,
# which AgentCore Runtime calls with the role so that X-Ray can write spans to the runtime's log group.
source "$(dirname "$0")/common.sh"
require_project
cd "$PROJECT_DIR" || exit 1

step "Write the policy files"
mkdir -p iam
cp "$SAMPLE_DIR/iam/runtime-deny.json" iam/runtime-deny.json
# The runtime is named <project>_<target>_<runtime>, where the CDK library writes each - of the target
# as _ (target dev-west gives <project>_dev_west_agent). AgentCore names its log group
# /aws/bedrock-agentcore/runtimes/<runtime ID>-<endpoint>, and its workload identity <runtime ID>.
runtime_id_prefix="${PROJECT_NAME}_${DEPLOY_TARGET//-/_}_${RUNTIME_NAME}-"
own_group="$(sed -n 's/^log_group *= *"\([^"]*\)".*/\1/p' "$BOX_PROFILE" | head -n1)" # a [telemetry] table of yours
jq -n --arg id "$runtime_id_prefix" --arg own "$own_group" '{
  Version: "2012-10-17",
  Statement: [
    {
      Sid: "OnlyOwnLogGroups",
      Effect: "Deny",
      Action: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      NotResource: ([
        "arn:aws:logs:*:*:log-group:/aws/bedrock-agentcore/runtimes/\($id)*",
        "arn:aws:logs:*:*:log-group:/aws/bedrock-agentcore/runtimes/\($id)*:log-stream:*"
      ] + (if $own == "" then [] else [
        "arn:aws:logs:*:*:log-group:\($own)",
        "arn:aws:logs:*:*:log-group:\($own):log-stream:*"
      ] end))
    },
    {
      Sid: "OnlyOwnWorkloadIdentity",
      Effect: "Deny",
      Action: [
        "bedrock-agentcore:GetWorkloadAccessToken",
        "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
        "bedrock-agentcore:GetWorkloadAccessTokenForUserId"
      ],
      NotResource: [
        "arn:aws:bedrock-agentcore:*:*:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:*:*:workload-identity-directory/default/workload-identity/\($id)*"
      ]
    }
  ]
}' >iam/runtime-own-resources.json
info "iam/runtime-deny.json, iam/runtime-own-resources.json (${runtime_id_prefix}*${own_group:+, $own_group})"

step "List them in the runtime's additionalPolicies in agentcore.json"
# A runtime's policy files resolve from its codeLocation (app/agent). Keeping them outside app/agent
# keeps them out of the container image.
tmp="$(mktemp)"
jq --arg rt "$RUNTIME_NAME" '
  def add($f): (. // []) as $a | if ($a | index($f)) then $a else $a + [$f] end;
  (.runtimes[] | select(.name == $rt) | .additionalPolicies) |=
    (add("../../iam/runtime-deny.json") | add("../../iam/runtime-own-resources.json"))
' agentcore/agentcore.json >"$tmp"
mv "$tmp" agentcore/agentcore.json
jq -c --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .additionalPolicies' agentcore/agentcore.json | sed 's/^/    /'
# 04_deploy.sh runs this with HARDEN_FROM_DEPLOY=1, then goes on to the deploy itself.
if [[ "${HARDEN_FROM_DEPLOY:-0}" != 1 ]]; then
  info "Next: scripts/04_deploy.sh, then scripts/05_verify.sh iam"
fi
