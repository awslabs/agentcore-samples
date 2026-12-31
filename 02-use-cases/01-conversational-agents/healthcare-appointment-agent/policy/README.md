# Dogwood policies for the healthcare voice agent

The Gateway's policy engine runs in **ENFORCE** mode and is deny-by-default. Every tool call the voice agent makes is evaluated against the policies in [`dogwood/`](dogwood/), one rule per `.dw` file. [Dogwood](../../../../01-features/07-centralize-and-govern-your-ai-infrastructure/02-policy/03-temporal-policies/docs/dogwood.md) is Cedar plus `when temporal { }` conditions over the session's tool history.

```bash
uv run policy/setup_policy.py                 # create/update the engine and policies, attach in ENFORCE mode
uv run policy/setup_policy.py --mode LOG_ONLY # evaluate and log only
uv run policy/setup_policy.py --print         # show the expanded statements
uv run policy/test_policy.py                  # deterministic decision-matrix test (real tokens, no LLM)
```

## Inputs the policies see

| Input | Source | Example |
| ----- | ------ | ------- |
| `principal` (`AgentCore::OAuthUser`) tags | Cognito access-token claims added by the pre-token Lambda | `principal.getTag("role") == "guardian"`, `principal.getTag("dependent_1")` |
| `action` | `AgentCore::Action::"<Target>___<tool>"` | `AgentCore::Action::"CalendarTools___holdSlot"` |
| `context.input.<arg>` | the tool arguments of the current call | `context.input.patient_id` |
| session history | earlier `::request` / `::response` / `::error` events in the same policy session (session id + user) | `FhirTools___verifyPatientIdentity::response{ output.status: "VERIFIED" }` |

The claims are `role` (guardian, patient or inactive, from the admin-only `custom:role` attribute), `patient_id` (from `custom:patient_id`) and `dependent_1` … `dependent_4`. The pre-token Lambda derives the dependents from HealthLake `RelatedPerson` resources whose identifier is the guardian's patient id. Cedar sees an array claim as one string, so the dependents are separate scalar claims.

## Macros

`setup_policy.py` expands three macros before uploading, so each `.dw` file stays readable:

- **`{{GATEWAY}}`** becomes `AgentCore::Gateway::"<gateway ARN>"`.
- **`{{IDENTITY}}`** means the caller is an active guardian or patient, and the call's `patient_id` is their own or one of their dependents':

  ```
  principal.hasTag("role") && (principal.getTag("role") == "guardian" || principal.getTag("role") == "patient")
  && context.input has patient_id
  && ((principal.hasTag("patient_id")  && context.input.patient_id == principal.getTag("patient_id"))
   || (principal.hasTag("dependent_1") && context.input.patient_id == principal.getTag("dependent_1"))
   || ... dependent_2, dependent_3, dependent_4)
  ```

- **`{{VERIFIED}}`** means this patient's identity was verified in this session within 30 minutes:

  ```
  formerly within 30m AgentCore::Action::"FhirTools___verifyPatientIdentity"::response{
    eventResource: resource, input.patient_id: context.input.patient_id, output.status: "VERIFIED" }
  ```

Permits are created before forbids, because a forbid with nothing to restrict is rejected as "Overly Restrictive". Any change to a temporal policy invalidates the engine's open policy sessions. The next call gets HTTP 409; the agent then starts a new session and retries.

## The rules

| File | Effect | Actions | Condition | Guarantee |
| ---- | ------ | ------- | --------- | --------- |
| `01_permit_profile_and_verify.dw` | permit | `FhirTools___getPatient`, `FhirTools___verifyPatientIdentity` | `{{IDENTITY}}` | You can look up and verify only yourself and your dependents. This rule also *records* the verify history the temporal rules depend on (a tool without a permit leaves no `::response` to match). |
| `02_permit_verified_access.dw` | permit | `searchImmunization`, `getPatientAppointments`, `holdSlot`, `rescheduleAppointment`, `cancelAppointment` | `{{VERIFIED}}` and `{{IDENTITY}}` | EMR immunizations and every calendar change for a child require that child's date of birth to have been verified **in this session**. Verifying John does not unlock Sofia, or Jane's own record. |
| `03_permit_book_held_slot.dw` | permit | `CalendarTools___bookAppointment` | `{{VERIFIED}}`, `{{IDENTITY}}` and `formerly within 10m holdSlot::response{ input.patient_id: context.input.patient_id, output.hold_id: context.input.hold_id }` | **Output-to-input integrity.** A booking must use a `hold_id` that `holdSlot` actually returned for the same patient in this session. A hallucinated id, another family's hold or a swapped `patient_id` is denied. Together with the system-prompt rule "book only after the caller says yes", the hold→book step is the parent's confirmation. |
| `04_permit_view_availability.dw` | permit | `CalendarTools___getAvailableSlots` | `principal.hasTag("patient_id")` | Any signed-in patient or guardian may see free slots (no patient data involved). |
| `05_forbid_verify_lockout.dw` | forbid | `FhirTools___verifyPatientIdentity` | `count` of `verifyPatientIdentity::response{ output.status: "MISMATCH" }` in 15 min `>= 3` | Stops brute-forcing a child's date of birth. After 3 wrong answers even the right one is refused in this session. |
| `06_forbid_booking_rate.dw` | forbid | `CalendarTools___bookAppointment` | `count` of `bookAppointment::response{ output.status: "BOOKED" }` in 1 h `>= 3` | At most 3 bookings per session per hour. It counts successful bookings: counting `::request` events also counted calls other policies had already denied, which would let a few rejected attempts block a legitimate booking. |
| `07_forbid_inactive.dw` | forbid | all actions | `principal.getTag("role") == "inactive"` | A deactivated account is blocked from every tool, whatever else would permit it. |

### Why rule 2 is one file but five policies

A temporal policy can't be scoped with `action in [...]` (the service rejects it). With a wildcard `action` scope and the action list in `when`, the policy no longer type-checks `context.input.patient_id`, because not every action has that input. The file therefore lists the tools in an `// @actions:` header and uses `action == {{ACTION}}`, and `setup_policy.py` creates one policy per tool (`hc_02_<tool>`).

### Authoring notes

- Temporal statements must be sent as `definition={"policy": {"statement": ...}}`. With the `cedar` wrapper, the parser rejects `when temporal`. Write `when temporal { }` before `when { }`.
- `output.<field>` is available only for fields declared in the tool's `outputSchema` (see `tools/*.json`), and only on `::response` events.
- `eventResource: resource` is required in every predicate.
- The client must send `x-amzn-bedrock-agentcore-policy-session-id` on every call. Without it the gateway rejects the call with "sessionId is required when temporal policies are enabled".

## What a decision looks like

A permitted call returns the tool's JSON result. A denied call never reaches the Lambda and comes back as a JSON-RPC error:

```json
{"code": -32002, "message": "Tool Execution Denied: Tool call not allowed due to policy enforcement [No policy applies to the request (denied by default).]"}
{"code": -32002, "message": "Tool Execution Denied: Tool call not allowed due to policy enforcement [Policy evaluation denied due to hc_05_forbid_verify_lockout-...]"}
```

The first message is a missing permit; the second names the forbid that fired. The voice agent's Runtime log records each decision without payloads, for example `policy_decision=DENY tool=FhirTools___getPatient status=POLICY_DENIED`.

## Decision matrix (from `test_policy.py`)

| Case | Expected | Rule |
| ---- | -------- | ---- |
| guardian1 `getPatient` self / pediatric-patient-001 | allow | 1 |
| guardian1 `getPatient` pediatric-patient-002, `pediatric-patient-0011`, `pediatric-patient-00` | deny | 1 |
| guardian2 `verifyPatientIdentity` on guardian1's child | deny | 1 |
| `searchImmunization` / `holdSlot` before verification | deny | 2 |
| `verifyPatientIdentity` correct DOB, then `searchImmunization` / `getPatientAppointments` | allow | 1, 2 |
| `searchImmunization` in a new session, or with the same session id and another user | deny | 2 |
| `searchImmunization` for adult-patient-001 after verifying the child only | deny | 2 |
| 3 wrong DOBs (each allowed, `MISMATCH`), then a 4th verify | deny | 5 |
| `bookAppointment` with a never-held id, another family's hold, or a swapped patient_id | deny | 3 |
| `bookAppointment` with real holds #1–#3 | allow | 3 |
| 4th `bookAppointment` in 1 h (valid hold) | deny | 6 |
| inactive1 `getPatient` own record / `getAvailableSlots` | deny | 7 |
| guardian1 `getAvailableSlots` | allow | 4 |
