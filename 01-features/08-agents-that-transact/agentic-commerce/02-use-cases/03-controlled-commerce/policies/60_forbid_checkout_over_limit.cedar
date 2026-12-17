// 60_forbid_checkout_over_limit.cedar. Policy layer: the cart cap, checked on the expected_total the agent sends.
// expected_total is a JSON number in tools.json, so Cedar compares it as a decimal; agent code always sends it
// as a number with a fraction. Cedar never sees real prices: the backend rejects any expected_total that is not
// the server-held cart total.
forbid(
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"Commerce___checkout",
  resource == AgentCore::Gateway::"{GATEWAY_ARN}"
)
when { context.input.expected_total.greaterThan(decimal("{CART_LIMIT_USD}")) };
