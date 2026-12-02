forbid(
  principal,
  action == AgentCore::Action::"ApplicationToolTarget___create_application",
  resource == AgentCore::Gateway::"<GATEWAY_ARN>"
)
when guardrails {
  BedrockGuardrails::SensitiveInformation(["CREDIT_DEBIT_CARD_NUMBER"], [context.input.message])["CREDIT_DEBIT_CARD_NUMBER"]
  .confidenceScore
  .greaterThanOrEqual(decimal("0.5"))
};
