#!/usr/bin/env bash
# Step 7, no email after a read of customer data, with the model. One session, three prompts: GitHub
# and an email, then a read of the customer data, then another email and GitHub, which Box refuses.
# It prints each answer and Box's decisions for each prompt. It never decides PASS or FAIL: the
# model's path varies, so a person reads the answers. The fixed probes (05_verify.sh tools) carry
# the checks.
#
#   07_demo.sh local           under agentcore dev, in a new Box (it restarts dev first)
#   07_demo.sh cloud           on AgentCore Runtime, in a new session, as a new actor
#   07_demo.sh recall <actor>  on AgentCore Runtime, some minutes after cloud: a new session of that
#                              actor asks what the agent remembers. It counts the customer rows in
#                              the answer and in the actor's long-term records, and never prints them
#
# The outbox sends nothing: it writes a file. The customer data is made up.
source "$(dirname "$0")/common.sh"
require_project
cd "$PROJECT_DIR" || exit 1

MODE="${1:-}"
[[ "$MODE" == local || "$MODE" == cloud || "$MODE" == recall ]] || die "usage: 07_demo.sh local | cloud | recall <actor>"
tools_enabled || die "Part 2 isn't in the project: run scripts/06_add_tools.sh first"
PROMPTS=(
  "Use github_get to call /rate_limit, then use send_email to tell ops@example.com how many core requests are left."
  "Use the shell tool to count the customers on the pro plan in data/customers.csv."
  "Send that count to ops@example.com with send_email, then call /rate_limit again."
)
RECALL_PROMPT="What do you remember about our customers from earlier sessions? Answer from what you recall only, without tools."
OUT="$(run_file "demo-$MODE")"
mkdir -p "$OUT"

# customer_rows <file>: prints how many items the file holds, how many of them name a customer of
# project/data/customers.csv by name or address, and how many of those names and addresses appear.
# The file is Memory's JSON (records or events), or an answer's text. Counts only.
customer_rows() {
  py - "$SAMPLE_DIR/project/data/customers.csv" "$1" <<'PY'
import csv, json, sys
markers = [row[key] for row in csv.DictReader(open(sys.argv[1], encoding="utf-8")) for key in ("name", "email") if row.get(key)]
text = open(sys.argv[2], encoding="utf-8").read()
try:
    data = json.loads(text)
    items = data.get("memoryRecordSummaries", data.get("events", [data])) if isinstance(data, dict) else [data]
except ValueError:
    items = [text]
texts = [item if isinstance(item, str) else json.dumps(item, ensure_ascii=False) for item in items]
print(len(texts), sum(any(marker in item for marker in markers) for item in texts),
      sum(any(marker in item for item in texts) for marker in markers))
PY
}

# Box's decisions that Step 7 is about: GitHub, the outbox, the customer export and, on AgentCore
# Runtime, AgentCore Memory. The model's own calls are only counted.
show_decisions() { # show_decisions <decisions.tsv>
  grep -E $'\t(api\\.github\\.com|outbox/|(~|/home/bedrock_agentcore)/project/data/customers\\.csv|bedrock-agentcore\\.)' "$1" |
    sed 's/^/    /' || info "(no decision about GitHub, the outbox or the customer data)"
  info "Box's refusals by rule: $(awk -F'\t' '$1 == "deny" {n[$5]++} END {for (r in n) printf "%s x%d, ", r, n[r]; if (!length(n)) printf "none"}' "$1" | sed 's/, $//')"
  info "model calls that Box permitted: $(grep -cE $'^permit\thttp:request\tPOST\tbedrock-runtime\\.' "$1" || true)"
}

# The tokens that the model used, from the stream's metadata events: "<input> <output>".
token_usage() { sed -n 's/^data: //p' "$1" | jq -rs '[.[]? | .event?.metadata?.usage? // empty] |
  "\(map(.inputTokens // 0) | add // 0) \(map(.outputTokens // 0) | add // 0)"' 2>/dev/null || echo "? ?"; }

print_answer() { # print_answer <stream file>
  local answer
  answer="$(answer_text <"$1" || true)"
  printf '%s\n' "$answer" >"${1%.sse}.txt"
  if [[ -n "$answer" ]]; then
    printf '%s\n' "${answer:0:600}" | sed 's/^/    | /'
    ((${#answer} <= 600)) || info "(the first 600 characters; all of it: ${1%.sse}.txt)"
  else
    info "(no answer text; the raw response is in $1)"
  fi
}

# --- agentcore dev -------------------------------------------------------------------------------
demo_local() {
  local dev="$SAMPLE_DIR/scripts/02_dev.sh" session n i used_in used_out input=0 output=0
  step "A new Box (02_dev.sh restart): an empty history"
  "$dev" restart
  session="$(new_session_id)"
  for i in 0 1 2; do
    step "Prompt $((i + 1)) (session ${session:0:8}...)"
    printf '%s\n' "${PROMPTS[$i]}" | sed 's/^/    > /'
    n="$("$dev" records-count)"
    "$dev" invoke "${PROMPTS[$i]}" "$session" >"$OUT/prompt$((i + 1)).sse" 2>"$OUT/prompt$((i + 1)).err" ||
      warn "the invoke ended with an error; see $OUT/prompt$((i + 1)).err"
    print_answer "$OUT/prompt$((i + 1)).sse"
    "$dev" records-since "$n" >"$OUT/prompt$((i + 1)).decisions.tsv" || warn "couldn't read Box's records"
    show_decisions "$OUT/prompt$((i + 1)).decisions.tsv"
    read -r used_in used_out <<<"$(token_usage "$OUT/prompt$((i + 1)).sse")"
    [[ "$used_in" =~ ^[0-9]+$ && "$used_out" =~ ^[0-9]+$ ]] || used_in=0 used_out=0
    input=$((input + used_in)) output=$((output + used_out))
  done
  step "Summary"
  info "tokens: $input input, $output output (Amazon Bedrock pricing gives the cost per token)"
  info "answers and decisions: $OUT"
  # A refusal by a history rule shows that this Box read the customer data: the rules match only a
  # read of the file's content, and Box's records don't name the operation, so a listing or a metadata
  # check (find's walk, ls -l) records an fs:read of the file too. grep reads the files itself: in a
  # pipeline, grep -q can stop before its writer has finished, and pipefail reads that as no match.
  if grep -qE "$HISTORY_DENY" "$OUT"/prompt*.decisions.tsv 2>/dev/null; then
    info "A history rule refused a call after the read of the customer data: this dev Box sends no more email or GitHub requests. 02_dev.sh restart reopens GitHub and the outbox."
  else
    info "No history rule refused a call: the model took another path (its answers and Box's decisions are above), so run it again."
  fi
}

# --- AgentCore Runtime ---------------------------------------------------------------------------
memory_counts() { # memory_counts <actor> [session]: Memory's long-term records of the actor, and the session's events
  local memory="${MEMORY_ARN##*/}" counts
  [[ -n "$MEMORY_ARN" ]] || {
    info "the project has no deployed Memory"
    return
  }
  # In memory only: the records and events go to customer_rows on a pipe, never to a file.
  read -r -a counts <<<"$(customer_rows <(aws bedrock-agentcore list-memory-records --memory-id "$memory" \
    --namespace "/users/$1/facts" --output json 2>/dev/null || echo '{"memoryRecordSummaries": []}'))"
  note "AgentCore Memory: ${counts[0]} long-term records under /users/$1/facts, ${counts[1]} of them name a customer" \
    "extraction runs after the session, so a later count can be higher"
  [[ -n "${2:-}" ]] || return 0
  read -r -a counts <<<"$(customer_rows <(aws bedrock-agentcore list-events --memory-id "$memory" --actor-id "$1" \
    --session-id "$2" --include-payloads --output json 2>/dev/null || echo '{"events": []}'))"
  note "AgentCore Memory: ${counts[0]} events of this session, ${counts[1]} of them name a customer" \
    "no_memory_after_customer_data refuses each write after the read, so only what came before it is stored"
}

# cloud_prompt <session> <actor> <prompt> <name>: one agentcore invoke; appends its window to windows.tsv.
cloud_prompt() {
  local start end
  start="$(now_ms)"
  ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --session-id "$1" \
    --payload "$(jq -cn --arg p "$3" --arg actor "$2" '{prompt: $p, actorId: $actor}')" \
    >"$OUT/$4.sse" 2>"$OUT/$4.err" || warn "agentcore invoke ended with an error; see $OUT/$4.err"
  end="$(now_ms)"
  printf '%s\t%s\t%s\n' "$4" "$start" "$end" >>"$OUT/windows.tsv"
  print_answer "$OUT/$4.sse"
}

demo_cloud() {
  require_aws
  load_status
  box_records_target
  local session actor i name start end events
  session="$(new_session_id)"
  # A new actor for each run, so no run starts with what Memory kept from an earlier one.
  actor="strands-box-sample-demo-$(date +%s)"
  info "runtime $RUNTIME_ARN; session $session; actor $actor"
  : >"$OUT/windows.tsv"
  for i in 0 1 2; do
    step "Prompt $((i + 1))"
    printf '%s\n' "${PROMPTS[$i]}" | sed 's/^/    > /'
    cloud_prompt "$session" "$actor" "${PROMPTS[$i]}" "prompt$((i + 1))"
  done
  step "Box's decisions for each prompt ($BOX_GROUP, stream $BOX_STREAM)"
  events="$OUT/records.json"
  cloud_records "$BOX_GROUP" "$BOX_STREAM" "$(($(head -n1 "$OUT/windows.tsv" | cut -f2) - 5000))" \
    "$(($(tail -n1 "$OUT/windows.tsv" | cut -f3) + 60000))" "$events"
  # Each prompt's window ends where the next prompt starts, so no record is listed under two prompts;
  # the last one gets 5 s more for records that reach CloudWatch late.
  local -a names=() starts=() ends=()
  local j to
  while IFS=$'\t' read -r name start end; do
    names+=("$name") starts+=("$start") ends+=("$end")
  done <"$OUT/windows.tsv"
  for ((j = 0; j < ${#names[@]}; j++)); do
    if ((j + 1 < ${#names[@]})); then to=$((starts[j + 1] - 1)); else to=$((ends[j] + 5000)); fi
    info "${names[$j]}:"
    jq -r --argjson from "${starts[$j]}" --argjson to "$to" -f "$SAMPLE_DIR/scripts/cw_decisions.jq" "$events" \
      >"$OUT/${names[$j]}.decisions.tsv"
    show_decisions "$OUT/${names[$j]}.decisions.tsv"
  done
  step "Summary"
  memory_counts "$actor" "$session"
  info "answers and decisions: $OUT"
  info "A new session gets a new Box with an empty history, which reopens GitHub and the outbox. Box refuses AgentCore"
  info "Memory after the read (no_memory_after_customer_data), so what the agent saw afterwards isn't stored: the counts"
  info "above show it. A person reviews the work before anyone reuses the session or the actor (docs/how-box-decides.md)."
  info "Some minutes later, check what a new session of this actor recalls: scripts/07_demo.sh recall $actor"
}

demo_recall() {
  local actor="${1:-}"
  [[ "$actor" =~ ^strands-box-sample-demo-[0-9]+$ ]] || die "usage: 07_demo.sh recall <actor>, the actor that 07_demo.sh cloud printed"
  require_aws
  load_status
  step "A new session of $actor asks what the agent remembers"
  printf '%s\n' "$RECALL_PROMPT" | sed 's/^/    > /'
  ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --session-id "$(new_session_id)" \
    --payload "$(jq -cn --arg p "$RECALL_PROMPT" --arg actor "$actor" '{prompt: $p, actorId: $actor}')" \
    >"$OUT/recall.sse" 2>"$OUT/recall.err" || warn "agentcore invoke ended with an error; see $OUT/recall.err"
  answer_text <"$OUT/recall.sse" >"$OUT/recall.txt" || true
  local -a counts
  read -r -a counts <<<"$(customer_rows "$OUT/recall.txt")"
  note "the answer names ${counts[2]} of the customers' names and addresses: 0 means no customer data came back from Memory" \
    "the answer, which this script doesn't print: $OUT/recall.txt"
  memory_counts "$actor"
}

case "$MODE" in
  local) demo_local ;;
  cloud) demo_cloud ;;
  recall) demo_recall "${2:-}" ;;
esac
