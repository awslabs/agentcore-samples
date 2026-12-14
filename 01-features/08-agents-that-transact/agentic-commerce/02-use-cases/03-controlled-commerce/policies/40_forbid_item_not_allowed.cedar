// 40_forbid_item_not_allowed.cedar. Policy layer: Cedar sees only the item_id the agent sends, never a price.
// Only the items in policy.item_quantity_caps can be added. A forbid always wins over a permit.
forbid(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___add_to_cart",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
unless { [{ALLOWED_ITEMS}].contains(context.input.item_id) };
