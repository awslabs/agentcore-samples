# Prints one tab-separated line per Box policy decision in the output of
# `aws logs filter-log-events --output json` for the stream that holds Box's records on AgentCore
# Runtime (otel-rt-logs in the runtime's log group, or the log group and stream of a cloudwatch_logs
# [telemetry] table of your own in the Box profile: box_records_target in common.sh).
# The columns are decisions.jq's, so one matcher reads dev and Runtime records: verdict, action
# (<server>::<tool> for an MCP tool call), HTTP method, target (host:port/path for an HTTP request
# or a WebSocket, host:port, file path or command line), and the rule that decided.
#
# A message is either one OTLP log record with its attributes as a map, as CloudWatch stores Box's
# records, or a whole OTLP export request (resourceLogs[], attributes as key/value lists).
#
#   jq -r -f cw_decisions.jq events.json
#   jq -r --arg verdict deny -f cw_decisions.jq events.json                     (denials only)
#   jq -r --argjson from <ms> --argjson to <ms> -f cw_decisions.jq events.json  (one time window)

($ARGS.named.verdict // "") as $only
| ($ARGS.named.from // 0) as $from
| ($ARGS.named.to // 1e18) as $to

# An OTLP AnyValue as a plain value; anything else as it is.
| def v:
    if type != "object" then .
    elif has("stringValue") then .stringValue
    elif has("intValue") then (.intValue | tonumber? // .)
    elif has("boolValue") then .boolValue
    elif has("doubleValue") then .doubleValue
    elif has("arrayValue") then [(.arrayValue.values // [])[] | v]
    elif has("kvlistValue") then ((.kvlistValue.values // []) | map({(.key): (.value | v)}) | add)
    else . end;
  def attrs:
    if type == "array" then (map({(.key): (.value | v)}) | add) // {}
    elif type == "object" then with_entries(.value |= v)
    else {} end;
  # Nanoseconds since the epoch, as a number or a string, to milliseconds.
  def ms: (if type == "string" then tonumber? // 0 else . end) / 1000000 | floor;

.events[]?
| . as $e
| ($e.message | fromjson? // null) as $m
| if ($m | type) != "object" then empty
  elif $m | has("resourceLogs") then
    $m.resourceLogs[]? | .scopeLogs[]? | select(.scope.name == "strands-box.policy") | .logRecords[]?
    | {time: ((.timeUnixNano // .observedTimeUnixNano // 0) | ms), attributes: ((.attributes // []) | attrs)}
  elif ($m.scope.name // $m.instrumentationScope.name // "") == "strands-box.policy" then
    {time: (($m.timeUnixNano // $m.observedTimeUnixNano // ($e.timestamp * 1000000)) | ms),
     attributes: (($m.attributes // {}) | attrs)}
  else empty end
| select(.time >= $from and .time <= $to)
| .attributes as $a
| ($a["strands.box.policy.verdict"] // "?") as $verdict
| select($only == "" or $verdict == $only)
| ($a["strands.box.policy.action"] // "?" | tostring) as $action
| [
    $verdict,
    (if ($action | contains(":")) or $action == "?" then $action
     else "\($a["strands.box.policy.category"] // "?")::\($action)" end),
    ($a["http.request.method"] // "-"),
    (
      if ($action == "http:request" or $action == "websocket:connect") and $a["strands.box.policy.resource"] then
        $a["strands.box.policy.resource"]
      elif $a["server.address"] then
        "\($a["server.address"]):\($a["server.port"] // "")"
      elif $a["file.path"] then
        $a["file.path"]
      elif $a["process.command"] then
        # The command, then its arguments; Box's argument list starts with the command itself.
        ($a["process.command"] | tostring) as $command
        | ($a["process.command_args"] // [] | map(tostring)) as $args
        | [$command] + (if ($args | length) > 0 and $args[0] == $command then $args[1:] else $args end) | join(" ")
      else
        ($a["strands.box.policy.resource"] // "-")
      end
    ),
    ($a["strands.box.policy.rule"] // "-")
  ]
| map(tostring)
| @tsv
