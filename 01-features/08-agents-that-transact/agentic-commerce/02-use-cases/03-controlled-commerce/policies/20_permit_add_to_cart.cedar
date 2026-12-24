// 20_permit_add_to_cart.cedar. Policy layer. Allow the agent's role to add items; the forbids below narrow it.
permit(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___add_to_cart",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
when { principal.id {AGENT_MATCH} };
