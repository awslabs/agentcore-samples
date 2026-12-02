forbid(
  principal,
  action == AgentCore::Action::"ApplicationToolTarget___create_application",
  resource == AgentCore::Gateway::"<GATEWAY_ARN>"
)
when guardrails {
  BedrockGuardrails::SensitiveInformation(["US_SOCIAL_SECURITY_NUMBER"], [context.input.message])["US_SOCIAL_SECURITY_NUMBER"]
  .confidenceScore
  .greaterThanOrEqual(decimal("0.5"))
};
