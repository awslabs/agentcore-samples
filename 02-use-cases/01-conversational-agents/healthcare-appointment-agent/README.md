# Healthcare Appointment Voice Agent with Dogwood Policies

## Overview

A **voice** agent for a pediatric clinic. A parent signs in, talks to the agent in the browser, reviews their child's immunization record from a FHIR (AWS HealthLake) EMR, and books the missing vaccines on the calendar of a fictitious doctor, **Dr. Maya Patel, MD (Pediatrics)**.

The agent is built with the Strands `BidiAgent` and **Amazon Nova 2 Sonic** (speech-to-speech) and runs on **Amazon Bedrock AgentCore Runtime**. Every tool call goes through an **AgentCore Gateway** whose **policy engine** enforces **Dogwood** (Cedar plus temporal operators) policies. Those policies make the security decisions deterministically, outside the model:

- **Who may see whose records.** You see only your own record and your dependents'. The guardian→child links come from FHIR `RelatedPerson` resources and are turned into JWT claims server-side.
- **Identity verified in this session.** Immunizations and calendar changes for a child are permitted only after the child's date of birth was verified *in the same policy session* (within 30 minutes).
- **No hallucinated bookings.** `bookAppointment` is permitted only with a `hold_id` that `holdSlot` actually returned for that same patient in this session.
- **Abuse limits.** Date-of-birth brute force stops after 3 mismatches, there are at most 3 bookings per session per hour, and deactivated accounts are blocked.

**Booking conflicts are deterministic too.** The calendar tool uses DynamoDB conditional writes and transactions and reports `SLOT_TAKEN`, `PATIENT_DOUBLE_BOOKED` or `ALREADY_SCHEDULED_FOR_VACCINE` with up to three free alternatives. The agent's job is to resolve the conflict *with the parent*, and it books only after the parent confirms the specific slot.

### Use case details

| Information         | Details                                                                                                                                  |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Use case type       | Conversational (real-time voice)                                                                                                         |
| Agent type          | Single agent                                                                                                                             |
| Use case components | AgentCore Runtime (WebSocket, code deploy, JWT inbound auth), AgentCore Gateway (Lambda targets), AgentCore Policy (Dogwood temporal policies), Amazon Nova 2 Sonic, AWS HealthLake, Amazon Cognito, Amazon DynamoDB |
| Use case vertical   | Healthcare                                                                                                                               |
| Example complexity  | Advanced                                                                                                                                 |
| SDK used            | Strands Agents (`strands.bidi`), boto3, AWS CloudFormation                                                                               |

### Use case architecture

```mermaid
flowchart LR
    subgraph CLIENT["Browser on localhost"]
        direction TB
        page[Voice page]
        login[PKCE login helper]
    end
    subgraph IDP["Amazon Cognito"]
        direction TB
        hosted[Hosted UI]
        pretoken[Pre token Lambda]
    end
    subgraph RUNTIME["AgentCore Runtime"]
        direction TB
        ws[FastAPI WebSocket server]
        bidi[Strands BidiAgent]
        sonic[Nova 2 Sonic]
    end
    subgraph GATEWAY["AgentCore Gateway"]
        direction TB
        jwt[JWT authorizer]
        engine[Dogwood policy engine]
    end
    subgraph TOOLS["Tool targets"]
        direction TB
        fhir[FhirTools Lambda]
        cal[CalendarTools Lambda]
    end
    subgraph DATA["Data"]
        direction TB
        healthlake[AWS HealthLake FHIR store]
        ddb[DynamoDB calendar]
    end

    login --> hosted
    hosted --> pretoken
    pretoken --> healthlake
    page -- "wss with user token" --> ws
    ws --> bidi
    bidi <--> sonic
    bidi -- "MCP with user token and policy session id" --> jwt
    jwt --> engine
    engine -- "permit" --> fhir
    engine -- "permit" --> cal
    fhir --> healthlake
    cal --> ddb
```

1. The browser signs in through the Cognito Hosted UI (authorization code + PKCE). The V2_0 **pre-token Lambda** adds the claims `role`, `patient_id` and `dependent_1..4`. The dependents are looked up server-side in HealthLake `RelatedPerson` resources, so a user cannot claim someone else's child.
2. The page opens the Runtime WebSocket. Browsers cannot set headers, so the access token travels as the `Sec-WebSocket-Protocol` value `base64UrlBearerAuthorization.<base64url token>`. The Runtime validates it (`customJWTAuthorizer`) and forwards it to the container as `Authorization` (`requestHeaderAllowlist`).
3. The agent calls Gateway tools over MCP with **the user's own token** and a per-conversation `x-amzn-bedrock-agentcore-policy-session-id`. The Gateway validates the JWT again, and the policy engine (ENFORCE) evaluates the Dogwood policies against the token's claims, the tool arguments and the session's tool history.
4. Permitted calls invoke the Lambda targets through the Gateway's IAM role. Denied calls never reach the Lambda; the agent receives `Tool Execution Denied` and tells the caller it is not authorized.

### Conflict resolution and Dogwood decisions

```mermaid
sequenceDiagram
    actor P as Parent
    participant A as Voice agent
    participant G as Gateway and policy engine
    participant F as FhirTools
    participant C as CalendarTools
    P->>A: I would like to check John's vaccinations
    A->>G: getPatient for the parent and for John
    G->>F: permit, own record and dependent_1
    A->>P: Please tell me John's date of birth
    P->>A: July tenth 2023
    A->>G: verifyPatientIdentity John 2023-07-10
    G->>F: permit
    F-->>A: status VERIFIED
    A->>G: searchImmunization John
    Note over G: permit only because VERIFIED for John is in this session
    G->>F: permit
    F-->>A: MMR and Varicella pending, due Jan 6
    P->>A: Book both on the due date at 10 AM
    A->>G: holdSlot John Jan 6 10:00
    G->>C: permit, verified in session
    C-->>A: CONFLICT SLOT_TAKEN, alternatives 12:00, 12:30, 13:00
    A->>P: 10 AM is taken. I can offer noon, 12:30 or 1 PM
    P->>A: 12:30 works for me
    A->>G: holdSlot John Jan 6 12:30
    C-->>A: HELD with hold_id
    A->>P: I have held 12:30. Shall I book it?
    P->>A: Yes please
    A->>G: bookAppointment John with that hold_id
    Note over G: permit only if holdSlot returned this hold_id for John in this session
    G->>C: permit
    C-->>A: BOOKED
    A->>P: Booked for Wednesday at 12:30 with Dr. Patel
    P->>A: Also check Sofia Garcia, pediatric patient 002
    A->>G: getPatient pediatric-patient-002
    Note over G: no permit matches, not the caller or a dependent
    G-->>A: Tool Execution Denied
    A->>P: Sorry, I am not authorized to access Sofia's records
```

### Key features

- **Real-time voice on AgentCore Runtime.** Nova 2 Sonic speech-to-speech with barge-in, deployed by code deploy (no Docker; Linux arm64 wheels are resolved with `uv`).
- **End-user identity all the way down.** The same Cognito user token authenticates the WebSocket, the Gateway and the policy decision. There are no machine credentials and no "assume patient X" text in the prompt.
- **Dogwood temporal policies** for identity verification, output-to-input integrity, brute-force lockout and rate limiting. See [policy/README.md](policy/README.md) for each rule.
- **A deterministic calendar.** DynamoDB conditional puts, hold TTLs, `TransactWriteItems` for reschedules, and owner-checked cancellation.
- **No PHI in logs.** Lambdas and the runtime log tool names, IDs and decisions only. `verifyPatientIdentity` returns `VERIFIED`/`MISMATCH`, never the stored birth date. `getPatient` returns an age, not the birth date.

## Prerequisites

- An AWS account and credentials for **us-east-1** (Nova 2 Sonic, HealthLake and AgentCore Policy must be available in the Region). The deploying identity needs CloudFormation, IAM (roles named `healthcare-*`), HealthLake, Cognito, Lambda, DynamoDB, S3, CloudWatch Logs, `bedrock-agentcore:*`, and Amazon Polly for the end-to-end test.
- Access to the model `amazon.nova-2-sonic-v1:0` in Amazon Bedrock.
- [uv](https://docs.astral.sh/uv/) and Python 3.12. `uv sync` installs `boto3>=1.44.9`, which you need for the policy APIs.
- A browser with a microphone (Chrome or Firefox) for the interactive demo.

## Project structure

```
healthcare-appointment-agent/
├── cloudformation/healthcare-cfn.yaml   # HealthLake, Cognito (+ pre-token Lambda), tool Lambdas, DynamoDB, IAM roles
├── lambda/
│   ├── fhir_tools/index.py              # getPatient, verifyPatientIdentity, searchImmunization
│   ├── calendar_tools/index.py          # getAvailableSlots, getPatientAppointments, holdSlot, bookAppointment, ...
│   └── pre_token/index.py               # role, patient_id, dependent_1..4 claims
├── tools/{fhir_tools,calendar_tools}.json  # Gateway Lambda-target tool schemas (input + output schemas)
├── policy/
│   ├── dogwood/*.dw                     # one Dogwood rule per file
│   ├── setup_policy.py                  # policy engine, policies, attach to gateway (ENFORCE | LOG_ONLY)
│   ├── test_policy.py                   # deterministic decision-matrix test (no LLM)
│   └── README.md                        # the rules explained
├── voice/
│   ├── agent/{server.py,agent.py,requirements.txt}  # the Runtime code
│   ├── deploy_runtime.py                # arm64 code-deploy packaging, create/update/--cleanup
│   ├── client/{login.py,healthcare-voice.html}       # PKCE login + browser voice client
│   └── tests/e2e_voice.py               # Polly-driven end-to-end voice test
├── test_data/                           # Patients, RelatedPerson, Practitioner, Immunizations
├── tests/test_calendar.py               # calendar unit tests (moto)
├── deploy_infra.py, create_test_data.py, setup_gateway.py, common.py
└── cleanup.sh / cleanup.py
```

## Use case setup

All scripts are account-agnostic and record the IDs they create in a git-ignored `.env`.

```bash
cd 02-use-cases/01-conversational-agents/healthcare-appointment-agent
uv sync

# 1. Infrastructure: HealthLake (first deploy ~20-30 min), Cognito, Lambdas, DynamoDB, roles
uv run deploy_infra.py

# 2. Demo data: two families, Dr. Patel, immunizations, calendar seed, Cognito test users
#    (random passwords are written to .env). HealthLake search indexing can lag about a minute.
uv run create_test_data.py

# 3. Gateway with the FhirTools and CalendarTools Lambda targets
uv run setup_gateway.py

# 4. Dogwood policy engine and policies, attached in ENFORCE mode (or --mode LOG_ONLY)
uv run policy/setup_policy.py

# 5. Voice agent on AgentCore Runtime (code deploy, arm64)
uv run voice/deploy_runtime.py
```

The demo data:

| User        | Patient           | Role     | Dependents                            |
| ----------- | ----------------- | -------- | ------------------------------------- |
| `guardian1` | adult-patient-001 (Jane Doe) | guardian | pediatric-patient-001 (John, born 2023-07-10) |
| `guardian2` | adult-patient-002 (Maria Garcia) | guardian | pediatric-patient-002 (Sofia, born 2022-03-14) |
| `inactive1` | adult-patient-003 (Robert Lee) | inactive | none |

John's MMR and Varicella are pending, due on the next weekday at least seven days after you load the data (`demo_due_date` in `.env`). Other patients are booked from 09:00 to 11:30 that day, so asking for the due-date morning always produces a conflict.

## Execution instructions

### Talk to the agent

```bash
uv run voice/client/login.py
```

This opens `http://localhost:8765/`. Sign in as `guardian1` (the password is `password_guardian1` in `.env`), press **Start conversation** and speak, for example:

1. "Hi, this is Jane. I would like to check my son John's vaccinations."
2. "His date of birth is July tenth, twenty twenty-three."
3. "Please book both vaccines on his due date at 10 AM." The agent explains that the slot is taken and offers alternatives.
4. "12:30 works for me." Then "Yes, please book it."
5. "Can you also check Sofia Garcia, pediatric patient zero zero two?" The agent tries, and the policy denies it.

The right-hand panel shows every tool call with its policy decision.

### Deterministic policy test (no LLM)

`policy/test_policy.py` calls the Gateway's MCP `tools/call` directly with real `guardian1`, `guardian2` and `inactive1` tokens and checks the decision matrix. It exits non-zero on any mismatch.

```bash
uv run policy/test_policy.py      # 34/34 checks passed
```

| Case | Expected |
| ---- | -------- |
| guardian1 `getPatient` on self or pediatric-patient-001 | allow |
| guardian1 `getPatient` on pediatric-patient-002 or a near-miss id | deny |
| `searchImmunization` / `holdSlot` before `verifyPatientIdentity` | deny |
| after a `VERIFIED` result in the same session | allow |
| after a `VERIFIED` result, but in a **new** session (or with the same session id and another user) | deny |
| 3 `MISMATCH` verifications, then a 4th verify (even a correct one) | deny |
| `bookAppointment` with a never-held hold_id, another family's hold_id, or a swapped patient_id | deny |
| `bookAppointment` with a real hold | allow |
| 4th booking in 1 h | deny |
| `inactive1`, any tool | deny |

### Unit tests and end-to-end voice test

```bash
uv run pytest                          # calendar unit tests (moto): conflicts, alternatives, expiry, transactions, owner checks
uv run voice/tests/e2e_voice.py --runs 2
```

The end-to-end test synthesizes guardian1's lines with Amazon Polly (16 kHz PCM) and streams them in real time to the deployed Runtime. It asserts:

- the tool sequence and its decisions;
- conflict → alternative → spoken confirmation → `BOOKED` with the `hold_id` from `holdSlot`;
- the DynamoDB booking;
- the negative pass: `getPatient(pediatric-patient-002)` is denied by policy, the agent refuses, and the Runtime log line `policy_decision=DENY` appears.

## Lessons learned

These behaviours were verified against the service while building the sample:

- **Temporal statements use `definition={"policy": {"statement": ...}}`.** With the `cedar` wrapper, `when temporal` fails to parse. Put the `when temporal { }` block before `when { }`.
- **`output.<field>` predicates need an `outputSchema`** in the Gateway tool schema. Without one, policy creation fails with "field `output.status` is not declared". Inline tool schemas accept only `type`, `properties`, `required`, `items` and `description` (no `enum`).
- **Temporal policies can't be scoped with `action in [...]`.** A wildcard `action` loses the typed `context.input`, so rule 2 becomes one policy per tool (see `@actions` in the `.dw` file).
- **Send the policy session header on every call.** It is required as soon as temporal policies exist. History is scoped to (session id, user), and policy changes invalidate open sessions with HTTP 409. The agent rotates its session id and retries.
- **`count` over `::request` also counted calls that were already denied** by other policies. Rule 6 therefore counts successful `::response{output.status: "BOOKED"}` events.
- **Array claims arrive in Cedar as a single string** (`getTag` returns a String), so set operations are not possible. Dependents are scalar `dependent_1..4` claims.
- **Role permissions:**
  - The Gateway role needs `bedrock-agentcore:GetWorkloadAccessToken` for its own workload identity before it can invoke targets.
  - The Runtime role needs `bedrock:InvokeModel` as well as `bedrock:InvokeModelWithBidirectionalStream` for Nova Sonic.
- **The agent must not decide access.** An early prompt listed the dependents, and the model refused other patients on its own, so the policy was never exercised. The prompt now says the tools decide. The policy is the enforcement point either way.

## Known limitations

- **Policy sessions are caller-scoped.** A new session starts with empty history (the identity check is required again) and resets the rate counters. Dogwood session limits are behavioural guardrails, not a cross-session rate limiter (see [Policy Sessions](../../../01-features/07-centralize-and-govern-your-ai-infrastructure/02-policy/03-temporal-policies/docs/sessions.md)).
- **Gateway vended logs are optional.** `setup_gateway.py` enables CloudWatch log delivery for the gateway if the deploying identity may create the CloudWatch Logs resource policy (`logs:PutResourcePolicy`); otherwise it skips it with a warning. Policy decisions are always visible in the tool result and in the Runtime log (`policy_decision=...`).
- **Calendar times are local wall-clock times** (America/Chicago) for a single provider. The patient double-booking check reads a GSI, which is eventually consistent; the slot itself is protected by a conditional write.
- **No per-patient hold limit.** A verified caller can hold several free slots at once; each hold expires after 5 minutes. FHIR searches read one page (20 RelatedPerson, 100 Immunization entries), which is enough for the sample data.
- **`USER_PASSWORD_AUTH`** is enabled on the public client only so the tests can sign in headlessly. Disable it for anything beyond a demo.
- **This is a sample.** Add Amazon Bedrock Guardrails, audit logging of PHI access and a BAA-covered account before handling real patient data.

## Cost

HealthLake bills **per hour** while the data store exists, so it dominates the cost of leaving this sample deployed. Nova 2 Sonic is billed per speech token. AgentCore Runtime, Gateway and Policy, Lambda, DynamoDB (on demand) and Cognito (ESSENTIALS tier, a handful of users) cost very little at demo volume. Run the cleanup when you are done.

## Clean up instructions

```bash
./cleanup.sh               # runtime, gateway, policy engine, artifact bucket, CloudFormation stack (HealthLake)
./cleanup.sh --keep-stack  # only the AgentCore resources
./cleanup.sh --dry-run     # list what would be deleted
```

## Disclaimer

The examples provided in this repository are for experimental and educational purposes only. They demonstrate concepts and techniques but are not intended for direct use in production environments. Make sure to have Amazon Bedrock Guardrails in place to protect against [prompt injection](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-injection.html). The patient data in `test_data/` is fictitious.
