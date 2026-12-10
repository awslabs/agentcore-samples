// 50_forbid_quantity_over_cap.cedar. Policy layer: Cedar sees only the item_id and quantity of this one call.
// quantity is a JSON integer in tools.json, so Cedar compares it as a Long. The backend applies the same
// caps to the whole cart, because a second call is a new decision here.
forbid(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___add_to_cart",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
when { {QUANTITY_CAP_CONDITIONS} };
