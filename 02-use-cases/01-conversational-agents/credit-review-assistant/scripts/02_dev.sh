#!/usr/bin/env bash
# Step 2: run the assistant in a Box on your machine with `agentcore dev`.
#
#   02_dev.sh up                        start agentcore dev in the background, once nothing else
#                                       listens on DEV_PORT; wait until this project's dev container
#                                       answers, then stop it again unless it listens only on loopback
#   02_dev.sh invoke "<prompt>" [session-id]
#                                       send a prompt as the loan officer ACTOR_ID, with agentcore
#                                       invoke --local, in that session when you name one (a session
#                                       keeps its conversation); at a terminal it prints the answer's
#                                       text, in a pipe the streamed events
#   02_dev.sh selftest [probe]          run the agent's isolation self-test (no model call)
#   02_dev.sh probe <suite> [session-id]
#                                       run one suite of fixed probes (no model call): selftest and
#                                       isolation, and with Part 2 its suites
#   02_dev.sh decisions [deny]          print Box's policy decisions from the running container
#   02_dev.sh records-count             how many lines the Box's records file has now
#   02_dev.sh records-since <n>         the decisions recorded after line n, once Box has written them
#   02_dev.sh logs                      follow agentcore dev's output
#   02_dev.sh down                      stop agentcore dev and its container
#   02_dev.sh restart                   down, then up: a new Box, with a fresh history
#
# Under agentcore dev, Box signs the agent's aws:// requests (Amazon Bedrock, and from Step 3 the
# bureau) with your own AWS identity: dev hands your credentials to Box in the container, and the agent
# holds stand-ins only. No role is assumed. Every session shares the dev run's Box, and so its history:
# only restart starts a new one. The probe payloads need SAMPLE_PROBES = "1" in [agent.env]
# (01_create.sh).
#
# Settings: DEV_PORT (8080); DEV_TRACES=1 keeps agentcore dev's trace collector, which listens on all
# interfaces, and then also needs DEV_ALLOW_NON_LOOPBACK=1, which keeps dev running with a listener that
# isn't on loopback (see .env.example).
source "$(dirname "$0")/common.sh"
require_project

DEV_LOG="$WORK_DIR/dev-$PROJECT_NAME.log"
DEV_PID="$WORK_DIR/dev-$PROJECT_NAME.pid"
DEV_URL="http://127.0.0.1:$DEV_PORT"
: "${DEV_TIMEOUT:=900}" # the first run builds the image

# The PID file counts only while it names this project's agentcore dev process.
dev_running() {
  [[ -f "$DEV_PID" ]] || return 1
  local pid
  pid="$(cat "$DEV_PID")"
  if [[ "$pid" =~ ^[0-9]+$ ]] && ps -p "$pid" -o command= 2>/dev/null | grep -q -- " dev --agent $RUNTIME_NAME --port $DEV_PORT"; then
    return 0
  fi
  rm -f "$DEV_PID"
  return 1
}

# The dev process and every process below it, comma-separated.
dev_tree_pids() {
  local queue pid child all
  queue="$1"
  all="$1"
  while [[ -n "$queue" ]]; do
    pid="${queue%% *}"
    if [[ "$queue" == *" "* ]]; then
      queue="${queue#* }"
    else
      queue=""
    fi
    for child in $(pgrep -P "$pid" 2>/dev/null || true); do
      all="$all,$child"
      queue="${queue:+$queue }$child"
    done
  done
  printf '%s' "$all"
}

# What listens on DEV_PORT now, one "<command> <pid> <address>" per line: from lsof, and on Linux
# from ss, which also shows sockets of other users, such as the container engine's.
port_listeners() {
  {
    lsof -nP -iTCP:"$DEV_PORT" -sTCP:LISTEN 2>/dev/null | awk '$1 != "COMMAND" {print $1, $2, $9}' || true
    if command -v ss >/dev/null; then
      ss -Hltn "sport = :$DEV_PORT" 2>/dev/null | awk '{print "(another-user)", "-", $4}' || true
    fi
  } | grep . | sort -u || true
}

# Prints "<command> <pid> <address>" for every TCP listener of the dev process tree and of port
# DEV_PORT, and returns 1 when one of them isn't on loopback, or when it can't look. It runs after
# /ping answered on DEV_PORT, so finding no listener at all means it couldn't see them.
check_listeners() {
  local pids listeners line address bad=0
  if ! command -v lsof >/dev/null; then
    printf 'lsof is not installed, so the listeners of agentcore dev cannot be checked\n'
    return 1
  fi
  pids="$(dev_tree_pids "$(cat "$DEV_PID")")"
  listeners="$({
    lsof -nP -a -p "$pids" -iTCP -sTCP:LISTEN 2>/dev/null || true
    lsof -nP -iTCP:"$DEV_PORT" -sTCP:LISTEN 2>/dev/null || true
  } | awk '$1 != "COMMAND" {print $1, $2, $9}' | sort -u)"
  if ! grep -qE ":$DEV_PORT\$" <<<"$listeners" && command -v ss >/dev/null; then
    # On Linux the port's listener can belong to root (docker-proxy), which lsof doesn't show; ss
    # shows every socket's address, without the process.
    listeners="$(printf '%s\n%s' "$listeners" \
      "$(ss -Hltn "sport = :$DEV_PORT" 2>/dev/null | awk '{print "(another-user)", "-", $4}')" | grep . | sort -u || true)"
  fi
  if [[ -z "$listeners" ]]; then
    printf "couldn't see the listener that answered /ping on port %s, so where dev listens is unknown (on Linux, install ss from iproute2, which also lists the sockets of other users, such as the container engine's)\n" "$DEV_PORT"
    return 1
  fi
  while read -r line; do
    address="${line##* }"
    if [[ "$address" =~ ^(127\.[0-9.]+|\[::1\]):[0-9]+$ ]]; then
      printf '%s  (loopback)\n' "$line"
    else
      printf '%s  (NOT loopback)\n' "$line"
      bad=1
    fi
  done <<<"$listeners"
  ((bad == 0))
}

# The ports that this project's dev container publishes, as the container tool prints them, such as
# "8080/tcp -> 127.0.0.1:8083"; nothing when the container isn't running.
container_ports() {
  local tool name
  tool="$(container_tool)"
  name="$(dev_container_name)"
  "$tool" port "$name" 2>/dev/null || true
}

# Warns when the services stack (Step 3) names another identity than yours as DeployerPrincipalArn:
# its APIs' resource policies then refuse the requests that Box signs with your identity. Read-only,
# and quiet when there's no stack or no AWS access.
warn_other_deployer() {
  local deployer mine
  command -v aws >/dev/null || return 0
  deployer="$(aws cloudformation describe-stacks --stack-name "$SERVICES_STACK" \
    --query "Stacks[0].Parameters[?ParameterKey=='DeployerPrincipalArn'].ParameterValue | [0]" --output text 2>/dev/null)" || return 0
  [[ -n "$deployer" && "$deployer" != None ]] || return 0
  mine="$(aws sts get-caller-identity --query Arn --output text 2>/dev/null)" || return 0
  if [[ "$(principal_name "$deployer")" != "$(principal_name "$mine")" || "$(cut -d: -f5 <<<"$deployer")" != "$(cut -d: -f5 <<<"$mine")" ]]; then
    warn "the services stack $SERVICES_STACK names another identity as DeployerPrincipalArn (${deployer##*/}), so its APIs refuse the requests that Box signs with yours ($(principal_name "$mine")). Run scripts/03_services.sh deploy with your identity."
  fi
}

up() {
  local traces_flag=--no-traces busy
  if [[ "$DEV_TRACES" == 1 ]]; then
    [[ "$DEV_ALLOW_NON_LOOPBACK" == 1 ]] ||
      die "DEV_TRACES=1 keeps agentcore dev's trace collector, which listens on all interfaces for a container runtime, so other machines on your network could reach it. Set DEV_ALLOW_NON_LOOPBACK=1 as well if you accept that, or leave DEV_TRACES unset."
    warn "DEV_TRACES=1: agentcore dev's trace collector listens on all interfaces (0.0.0.0) while dev runs"
    traces_flag=""
  fi
  if dev_running; then
    info "agentcore dev is already running (pid $(cat "$DEV_PID"))"
  else
    # Another process on DEV_PORT, such as another project's dev container, would answer this script's
    # checks in place of this project's agent. A container that just stopped can hold the port for a
    # few seconds, so this waits up to 20 s for it to be free.
    for _ in $(seq 1 10); do
      busy="$(port_listeners)"
      if [[ -z "$busy" && "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$DEV_URL/ping" || true)" == 000 ]]; then
        busy=""
        break
      fi
      busy="${busy:-something answers on $DEV_URL}"
      sleep 2
    done
    [[ -z "$busy" ]] || die "port $DEV_PORT is in use (${busy//$'\n'/; }): stop that process, or set DEV_PORT in .env to a free port"
    step "Start agentcore dev on port $DEV_PORT (output: $DEV_LOG)"
    local -a cli
    read -r -a cli <<<"$AGENTCORE"
    (
      cd "$PROJECT_DIR" || exit 1
      # Detached from this shell's input and output, so the caller doesn't wait on it. --no-traces:
      # for a container runtime, dev's trace collector listens on all interfaces.
      nohup "${cli[@]}" dev --agent "$RUNTIME_NAME" --port "$DEV_PORT" ${traces_flag:+"$traces_flag"} \
        </dev/null >"$DEV_LOG" 2>&1 &
      echo $! >"$DEV_PID"
    )
  fi

  step "Wait for the agent in its Box to answer $DEV_URL/ping"
  local waited=0
  while true; do
    # This project's dev process first: an answer on the port counts only while it runs.
    if ! dev_running; then
      tail -n 40 "$DEV_LOG" >&2 || true
      # A race in the container engine's image store (containerd): it removed a layer of the old
      # image while it unpacked the new one under the same name. Seen with Finch, when dev rebuilt
      # a changed image. Nothing in the project causes it, and the next run builds from the cache.
      if grep -q 'failed to prepare extraction snapshot' "$DEV_LOG" 2>/dev/null; then
        warn "the container engine lost a layer while it replaced dev's image (a race in its image store, not a problem with the project): run 02_dev.sh up again"
      fi
      die "agentcore dev exited; see $DEV_LOG"
    fi
    [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$DEV_URL/ping" || true)" == "200" ]] && break
    ((waited >= DEV_TIMEOUT)) && die "no answer after ${DEV_TIMEOUT}s; see $DEV_LOG"
    sleep 5
    waited=$((waited + 5))
  done
  # The answer must come from this project's dev container, on DEV_PORT.
  if ! dev_running || grep -q 'is already in use' "$DEV_LOG" 2>/dev/null; then
    die "something other than this project's agentcore dev answers on port $DEV_PORT; see $DEV_LOG"
  fi
  if ! grep -qE "(^|[^0-9])$DEV_PORT\$" <<<"$(container_ports)"; then
    down
    die "this project's dev container, $(dev_container_name), doesn't publish port $DEV_PORT, so another process answered there; this script stopped dev"
  fi
  info "the agent answers after ${waited}s, from this project's dev container ($(dev_container_name))"

  step "Check where agentcore dev listens"
  local report
  if report="$(check_listeners)"; then
    printf '%s\n' "$report" | sed 's/^/    /'
    info "loopback only: other machines can't reach the dev agent"
  elif [[ "$DEV_ALLOW_NON_LOOPBACK" == 1 ]]; then
    printf '%s\n' "$report" | sed 's/^/    /'
    warn "DEV_ALLOW_NON_LOOPBACK=1: dev keeps running. While it runs, any machine that can reach this one on the ports marked NOT loopback can connect to them, without credentials (the trace collector takes trace data). The agent itself stays on 127.0.0.1:$DEV_PORT."
  else
    printf '%s\n' "$report" | sed 's/^/    /'
    down
    die "agentcore dev listened on an address other than loopback (or the listeners couldn't be checked), so this script stopped it. Set DEV_ALLOW_NON_LOOPBACK=1 to accept that."
  fi

  step "Who signs the agent's AWS requests under dev"
  info "Box, with your own AWS identity${AWS_PROFILE:+ (profile $AWS_PROFILE)}: dev passes your credentials to Box in the container,"
  info "and the agent holds stand-ins only. Box warns once for each destination (B0602):"
  grep -h 'B0602' "$DEV_LOG" 2>/dev/null | sed -e 's/^\[agent\] //' -e 's/^/      /' || true
  warn_other_deployer
}

down() {
  step "Stop agentcore dev"
  if dev_running; then
    local pid
    pid="$(cat "$DEV_PID")"
    kill -INT "$pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 1
    done
    kill -TERM "$pid" 2>/dev/null || true
  fi
  rm -f "$DEV_PID"
  "$(container_tool)" rm -f "$(dev_container_name)" >/dev/null 2>&1 || true
  info "stopped"
}

invoke() {
  local prompt="${1:?usage: 02_dev.sh invoke \"<prompt>\" [session-id]}" session="${2:-}" payload
  local -a args=()
  [[ -z "$session" ]] || args=(--session-id "$session")
  payload="$(jq -cn --arg p "$prompt" --arg actor "$ACTOR_ID" '{prompt: $p, actorId: $actor}')"
  # At a terminal, the assistant's answer as text. In a pipe or a file, as 05_verify.sh and 07_demo.sh
  # read it, the streamed events. A reply that isn't a stream, such as the agent's JSON refusal of an
  # actorId it doesn't accept, shows at a terminal only as the CLI's summary on stderr.
  if [[ -t 1 ]]; then
    (cd "$PROJECT_DIR" && ac invoke --runtime "$RUNTIME_NAME" --local --port "$DEV_PORT" ${args[@]+"${args[@]}"} --payload "$payload") | answer_text_tty
    echo
  else
    (cd "$PROJECT_DIR" && ac invoke --runtime "$RUNTIME_NAME" --local --port "$DEV_PORT" ${args[@]+"${args[@]}"} --payload "$payload")
  fi
}

selftest() {
  curl -sS --max-time 180 -X POST "$DEV_URL/invocations" \
    -H 'Content-Type: application/json' \
    -H "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: $(new_session_id)" \
    -d "$(jq -cn --arg p "${1:-all}" '{selftest: $p}')"
}

# One suite of fixed probes ({"probe": suite}). Prints the JSON result.
probe() {
  local suite="${1:?usage: 02_dev.sh probe <suite> [session-id]}" session="${2:-}"
  [[ -n "$session" ]] || session="$(new_session_id)"
  curl -sS --max-time 900 -X POST "$DEV_URL/invocations" \
    -H 'Content-Type: application/json' \
    -H "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: $session" \
    -d "$(jq -cn --arg p "$suite" '{probe: $p}')"
}

# Box writes its decisions to ~/.strands/box/r/<box-id>/records.jsonl inside the container (dev prints
# the path when it starts). The file goes away with the container, so these copy it out.
records_path() {
  local tool container path
  tool="$(container_tool)"
  container="$(dev_container_name)"
  path="$(sed -n 's/.*(records: \(.*records\.jsonl\)).*/\1/p' "$DEV_LOG" 2>/dev/null | tail -n 1)"
  if [[ -z "$path" ]] || ! "$tool" exec "$container" test -f "$path" 2>/dev/null; then
    # shellcheck disable=SC2016 # $HOME expands in the container
    path="$("$tool" exec "$container" sh -c 'ls -1t "$HOME"/.strands/box/r/*/records.jsonl 2>/dev/null | head -n 1' || true)"
  fi
  printf '%s' "$path"
}

# copy_records <output>: copies the records file out of the container; returns 1 when there's none.
copy_records() {
  local path
  path="$(records_path)"
  [[ -n "$path" ]] || return 1
  "$(container_tool)" exec "$(dev_container_name)" cat "$path" >"$1"
}

decisions() {
  copy_records "$(run_file dev-records.jsonl)" ||
    die "no Box records found in container $(dev_container_name) (is agentcore dev running?)"
  jq -r --arg verdict "${1:-}" -f "$SAMPLE_DIR/scripts/decisions.jq" "$(run_file dev-records.jsonl)"
}

records_count() {
  local copy
  copy="$(run_file dev-records.count.jsonl)"
  if copy_records "$copy"; then
    wc -l <"$copy" | tr -d ' '
  else
    echo 0
  fi
}

# Box writes its records in batches about a second apart. This waits until the file's line count
# has stayed the same for two polls 2 seconds apart (at most 40 seconds), then prints the decisions
# after line n. The file holds both log and span lines; decisions.jq keeps the decisions.
records_since() {
  local from="${1:?usage: 02_dev.sh records-since <line count>}" copy last=-1 now same=0
  [[ "$from" =~ ^[0-9]+$ ]] || die "records-since takes a line count, not '$from'"
  copy="$(run_file dev-records.since.jsonl)"
  sleep 2
  for _ in $(seq 1 20); do
    copy_records "$copy" || die "no Box records found in container $(dev_container_name) (is agentcore dev running?)"
    now="$(wc -l <"$copy" | tr -d ' ')"
    if [[ "$now" == "$last" ]]; then
      same=$((same + 1))
      ((same >= 2)) && break
    else
      same=0
    fi
    last="$now"
    sleep 2
  done
  # Complete lines only: Box may be writing the last one.
  ((now > from)) || return 0
  sed -n "$((from + 1)),${now}p" "$copy" | jq -c -R 'fromjson? // empty' |
    jq -r -f "$SAMPLE_DIR/scripts/decisions.jq"
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  restart)
    down
    up
    ;;
  invoke) invoke "${2:-}" "${3:-}" ;;
  selftest) selftest "${2:-all}" ;;
  decisions) decisions "${2:-}" ;;
  logs) tail -n 200 -f "$DEV_LOG" ;;
  probe) probe "${2:-}" "${3:-}" ;;
  records-count) records_count ;;
  records-since) records_since "${2:-}" ;;
  *) die "usage: 02_dev.sh up|down|restart|invoke|selftest|probe|decisions|records-count|records-since|logs" ;;
esac
