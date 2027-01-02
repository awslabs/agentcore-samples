# Prints one tab-separated line per Box policy decision in a records.jsonl file.
# Box writes OTLP-JSON, one export request per line. Columns: verdict, action, HTTP method, target,
# and the rule that decided. The action of an MCP tool call is <server>::<tool>, such as
# outbox::send_email. The target is host:port/path for an HTTP request or a WebSocket, host:port for
# a connection, the file path, the command with its arguments (which Box redacts), or else the
# resource that the record names.
#
#   jq -r -f decisions.jq records.jsonl
#   jq -r --arg verdict deny -f decisions.jq records.jsonl    (denials only)

($ARGS.named.verdict // "") as $only
| select(.resourceLogs != null)
| .resourceLogs[].scopeLogs[]
| select(.scope.name == "strands-box.policy")
| .logRecords[]
| (.attributes | map({(.key): .value}) | add) as $a
| ($a["strands.box.policy.verdict"].stringValue // "?") as $verdict
| select($only == "" or $verdict == $only)
| ($a["strands.box.policy.action"].stringValue // "?") as $action
| [
    $verdict,
    (if ($action | contains(":")) or $action == "?" then $action
     else "\($a["strands.box.policy.category"].stringValue // "?")::\($action)" end),
    ($a["http.request.method"].stringValue // "-"),
    (
      if ($action == "http:request" or $action == "websocket:connect") and $a["strands.box.policy.resource"] then
        $a["strands.box.policy.resource"].stringValue
      elif $a["server.address"] then
        "\($a["server.address"].stringValue):\($a["server.port"].intValue // "")"
      elif $a["file.path"] then
        $a["file.path"].stringValue
      elif $a["process.command"] then
        # The command, then its arguments; Box's argument list starts with the command itself.
        $a["process.command"].stringValue as $command
        | [$a["process.command_args"].arrayValue.values[]?.stringValue] as $args
        | [$command] + (if ($args | length) > 0 and $args[0] == $command then $args[1:] else $args end) | join(" ")
      else
        ($a["strands.box.policy.resource"].stringValue // "-")
      end
    ),
    ($a["strands.box.policy.rule"].stringValue // "-")
  ]
| @tsv
