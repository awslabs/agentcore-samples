// 10_permit_search_catalog.cedar. Policy layer. The engine denies by default. Allow only the agent's role to read the catalog.
permit(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___search_catalog",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
when { principal.id {AGENT_MATCH} };
