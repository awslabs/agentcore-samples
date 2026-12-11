forbid(
  principal,
  action == AgentCore::Action::"ApplicationToolTarget___create_application",
  resource == AgentCore::Gateway::"<GATEWAY_ARN>"
)
when guardrails {
  BedrockGuardrails::PromptAttack(["JAILBREAK"], [context.input.message])["JAILBREAK"]
  .confidenceScore
  .greaterThanOrEqual(decimal("0.7"))
};
