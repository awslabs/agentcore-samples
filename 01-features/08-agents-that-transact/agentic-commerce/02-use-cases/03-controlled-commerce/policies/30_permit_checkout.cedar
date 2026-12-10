// 30_permit_checkout.cedar. Policy layer. Allow the agent's role to check out; the cart cap below narrows it.
permit(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___checkout",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
when { principal.id {AGENT_MATCH} };
