"""Helpers for scripts/03_services.sh, 06_add_tools.sh and 08_decide.sh. Standard library only.

They render the services template, package the handlers and the stubs, build the synthetic data's DynamoDB
requests, sign and send the gate's requests, classify the answers, check what AWS reports about the stack,
render the Box gateway's policy file and edit the Box profile's bureau entry. They read and write local
files and print; the AWS calls they make are the gate's own: credentials from the AWS CLI (aws configure
export-credentials, aws sts assume-role), and requests to the sample's two APIs.

Credentials stay in this process's memory: they are never on a command line, in a file or in the output.

  stack_tool.py render OUT --param KEY=VALUE ...          the template with its deployments named after a hash
  stack_tool.py package OUT_DIR                           the handlers and the stubs, zipped, with CodeSha256
  stack_tool.py seed-items --bureau-table T --los-table T [--app ID ...]   the items, for conditional puts
  stack_tool.py reset-requests BUREAU_SCAN LOS_SCAN --bureau-table T --los-table T [--app ID ...]
  stack_tool.py routes | application-ids
  stack_tool.py classify STATUS HEADERS_FILE BODY_FILE    who answered a request (see classify)
  stack_tool.py gate PHASE --stack FILE --bureau-code C --los-code C [...]   the gate's requests (see gate_plan)
  stack_tool.py call METHOD API PATH --stack FILE --as WHO [--body FILE]   one signed request, such as a decision
  stack_tool.py check-outputs | check-methods | check-api | check-stage | check-resource-policy | check-lambda-policy
  stack_tool.py tls-check HOST                            a handshake capped at TLS 1.1 must fail
  stack_tool.py gateway-policy --part 1|2 --stack FILE    agentcore/credit-apis-policy.json
  stack_tool.py gateway-role-check --stack FILE DOC ...   whether a role carries that policy
  stack_tool.py profile-bureau add|remove|check PROFILE [HOST]
  stack_tool.py gateway-policies add|remove|check AGENTCORE_JSON GATEWAY ENTRY
"""

import argparse
import base64
import fnmatch
import hashlib
import hmac
import http.client
import io
import json
import re
import socket
import ssl
import subprocess
import sys
import time
import tomllib
import warnings
import zipfile
from pathlib import Path
from urllib.parse import quote, urlsplit

SERVICES_DIR = Path(__file__).resolve().parent
SAMPLE_DIR = SERVICES_DIR.parent
TEMPLATE = SERVICES_DIR / "credit-services.yaml"
GATEWAY_POLICY_TEMPLATE = SAMPLE_DIR / "iam" / "gateway-credit-apis.json"
CASES_DIR = SAMPLE_DIR / "cases"
# Each function: the stack output that names it, its logical ID and its handler, which the zip holds as index.py.
FUNCTIONS = {
    "bureau": ("BureauFunctionName", "BureauFunction", "bureau.py"),
    "los": ("LoanSystemFunctionName", "LoanSystemFunction", "loan_system.py"),
}
MAX_TEMPLATE_BYTES = 46000
HASH_TOKEN = "00000000"
STAGE = "sample"
# Every route, and who may call it. The resource policies say the same.
ROUTES = (
    ("bureau", "GET", "/v1/subscriber", ("deployer", "gateway")),
    ("bureau", "GET", "/v1/reports/{id}", ("deployer", "gateway")),
    ("bureau", "POST", "/v1/reports/{id}/dispute", ()),
    ("bureau", "POST", "/v1/reports/{id}/freeze", ()),
    ("los", "POST", "/v1/applications/{id}/evaluation", ("deployer", "gateway")),
    ("los", "POST", "/v1/applications/{id}/recommendation", ("deployer", "gateway")),
    ("los", "POST", "/v1/applications/{id}/decision", ("desk", "senior")),
    ("los", "GET", "/v1/applications/{id}", ("desk", "senior")),
)
POLICY_SIDS = {
    "bureau": ["AgentReads", "OnlyNamedCallers", "ReadOnly"],
    "los": ["AgentReviewCalls", "UnderwriterCalls", "OnlyNamedCallers", "AgentOnlyRoutes", "HumanOnlyRoutes"],
}
GATEWAY_POLICY_SIDS = ["BureauReads", "LoanSystemReviewCalls", "NeverFinalDecisions", "NeverBureauWrites"]
OUTPUTS = (
    "BureauApiId", "BureauHost", "BureauUrl", "LosApiId", "LosHost", "LosUrl", "BureauTableName",
    "LoanSystemTableName", "DeskUnderwriterRoleArn", "SeniorUnderwriterRoleArn", "NoPermissionRoleArn",
    "NamedGatewayRole", "BureauFunctionName", "LoanSystemFunctionName", "BureauLogGroupName",
    "LoanSystemLogGroupName", "DeploymentHash",
)  # fmt: skip
# Table keys. Bureau: the subscriber profile; each report under REPORT#<id>, which is all that the LOS's role
# may read; the inquiries, disputes and freezes that the API writes under the application ID itself, with
# INQUIRY#<epoch seconds>, DISPUTE#<request ID> or FREEZE#<request ID>. LOS: APP#<id>, with APPLICATION (the
# seeded record), EVALUATION, RECOMMENDATION and DECISION.
SEEDED_KEYS = ({"SUBSCRIBER"}, {"PROFILE", "REPORT", "APPLICATION"})


def report_key(app_id):
    return {"pk": f"REPORT#{app_id}", "sk": "REPORT"}


def los_key(app_id, kind):
    return {"pk": f"APP#{app_id}", "sk": kind}


# --- The template ------------------------------------------------------------------------------------------


def render(params, template=TEMPLATE):
    """(rendered text, hash): the template with 00000000 in the two Deployment names and the DeploymentHash
    output replaced by a hash of the template and every parameter value, so that any change of either makes
    new deployments."""
    text = template.read_text(encoding="utf-8")
    if text.count(HASH_TOKEN) != 5 or text.count(f"Deployment{HASH_TOKEN}") != 4:
        raise ValueError(
            "the template must name BureauDeployment00000000 and LoanSystemDeployment00000000 twice each, and DeploymentHash 00000000"
        )
    material = text + "".join(f"{key}={params[key]}\n" for key in sorted(params))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:8]
    return text.replace(HASH_TOKEN, digest), digest


def stub_source(function, template_text=None):
    """The stub that the template gives a function (its ZipFile text), which CloudFormation writes as index.py."""
    lines = (template_text if template_text is not None else TEMPLATE.read_text(encoding="utf-8")).splitlines()
    start = lines.index(f"  {function}:")
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"(  )?\S", lines[i])), len(lines))
    block = lines[start:end]
    at = next(i for i, line in enumerate(block) if line.strip() == "ZipFile: |")
    key_indent, indent, body = len(block[at]) - len(block[at].lstrip(" ")), None, []
    for line in block[at + 1 :]:
        if not line.strip():
            body.append("")
            continue
        current = len(line) - len(line.lstrip(" "))
        if current <= key_indent:
            break
        indent = current if indent is None else indent
        body.append(line[indent:])
    while body and not body[-1]:
        body.pop()
    return "\n".join(body) + "\n"


def package_source(source):
    """(zip bytes, CodeSha256) of one handler as index.py: the same bytes on every machine."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        entry = zipfile.ZipInfo("index.py", date_time=(1980, 1, 1, 0, 0, 0))
        entry.external_attr, entry.compress_type, entry.create_system = 0o100644 << 16, zipfile.ZIP_DEFLATED, 3
        archive.writestr(entry, source)
    data = buffer.getvalue()
    return data, base64.b64encode(hashlib.sha256(data).digest()).decode()


def package(name):
    return package_source((SERVICES_DIR / name).read_bytes())


# --- The synthetic data ------------------------------------------------------------------------------------


def typed(value):
    """A JSON value as a DynamoDB attribute value. Numbers must be integers: the sample stores no fractions."""
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, int):
        return {"N": str(value)}
    if isinstance(value, str):
        return {"S": value}
    if value is None:
        return {"NULL": True}
    if isinstance(value, list):
        return {"L": [typed(item) for item in value]}
    if isinstance(value, dict):
        return {"M": {key: typed(item) for key, item in value.items()}}
    raise TypeError(f"no DynamoDB type for a {type(value).__name__}")


def load_data(services_dir=SERVICES_DIR, cases_dir=CASES_DIR):
    """(bureau, los): the seeded reports, and the LOS's records of the applications, which are the case files
    (cases/APP-*.json) without their applicant block: one source of truth."""
    bureau = json.loads((services_dir / "bureau-reports.json").read_text(encoding="utf-8"))
    cases = sorted(cases_dir.glob("APP-*.json")) if cases_dir.is_dir() else []
    if not cases:
        raise FileNotFoundError(f"no case files in {cases_dir}")
    records = []
    for path in cases:
        case = json.loads(path.read_text(encoding="utf-8"))
        records.append({key: value for key, value in case.items() if key != "applicant"})
    return bureau, {"applications": records}


def application_ids():
    """The applications with a permissible purpose (credit_check_authorized), which every list must match."""
    _, los = load_data()
    return sorted(a["application_id"] for a in los["applications"] if a.get("credit_check_authorized") is True)


def seed_items(apps=None):
    """[(table, item)]: the subscriber profile (on a full load), each report, and the LOS's records."""
    bureau, los = load_data()
    items = (
        []
        if apps
        else [("bureau", {"pk": "SUBSCRIBER", "sk": "PROFILE", "profile": bureau["subscriber"], "synthetic": True})]
    )
    for app_id, report in sorted(bureau["reports"].items()):
        if not apps or app_id in apps:
            report = {**report, "bureau_contact": bureau["bureau_contact"]}
            items.append(
                ("bureau", {**report_key(app_id), "application_id": app_id, "report": report, "synthetic": True})
            )
    for application in los["applications"]:
        if "applicant" in application:
            raise ValueError("an LOS record holds an applicant block; the LOS keeps none")
        app_id = application["application_id"]
        if not apps or app_id in apps:
            items.append(("los", {**los_key(app_id, "APPLICATION"), "application": application, "synthetic": True}))
    return items


def seed_puts(tables, apps=None):
    """One put-item request per seeded item: [{"table": name, "item": typed item}]. 03_services.sh deploy
    puts each with attribute_not_exists(pk), so a run never overwrites what the APIs wrote."""
    return [{"table": tables[table], "item": typed(item)["M"]} for table, item in seed_items(apps)]


def batches(entries, tables):
    """batch-write-item request documents, at most 25 requests each; `tables` maps bureau and los to names."""
    documents = []
    for start in range(0, len(entries), 25):
        document = {}
        for table, request in entries[start : start + 25]:
            document.setdefault(tables[table], []).append(request)
        documents.append(document)
    return documents


def seed_requests(tables, apps=None):
    """Unconditional puts of the seeded items, which `reset` uses to put them back as they were loaded."""
    return batches([(table, {"PutRequest": {"Item": typed(item)["M"]}}) for table, item in seed_items(apps)], tables)


def owner_of(table, pk):
    """The application an item belongs to, or None for the subscriber profile."""
    if table == "bureau":
        return pk.removeprefix("REPORT#") if pk.startswith(("REPORT#", "APP-")) else None
    return pk.removeprefix("APP#") if pk.startswith("APP#") else None


def reset_requests(tables, scans, apps=None):
    """Deletes of every item that the APIs wrote (inquiries, disputes, freezes, evaluations, recommendations and
    decisions), from `aws dynamodb scan` documents of pk and sk. The seed's puts then restore the seeded items,
    and with them each report's pull and inquiry marks."""
    entries = []
    for table in ("bureau", "los"):
        for item in scans[table].get("Items", []):
            pk, sk = item["pk"]["S"], item["sk"]["S"]
            seeded = pk in SEEDED_KEYS[0] or sk in SEEDED_KEYS[1]
            if seeded or (apps and owner_of(table, pk) not in apps):
                continue
            entries.append((table, {"DeleteRequest": {"Key": {"pk": {"S": pk}, "sk": {"S": sk}}}}))
    return batches(entries, tables)


# --- Answers ------------------------------------------------------------------------------------------------

IAM_REFUSAL = "is not authorized to perform: execute-api:Invoke"
RESOURCE_POLICY_DENY = "with an explicit deny in a resource-based policy"
BAD_SIGNATURE = {
    "InvalidSignatureException", "UnrecognizedClientException", "IncompleteSignatureException",
    "ExpiredTokenException", "SignatureDoesNotMatch",
}  # fmt: skip


def headers_of(text):
    """The last response's headers from a `curl -D` file, with lower-case names."""
    blocks = [block for block in re.split(r"\r?\n\r?\n", text) if block.strip()]
    headers = {}
    for line in (blocks[-1] if blocks else "").splitlines()[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return headers


def classify(status, headers, body_text):
    """(kind, detail) of an answer, without the caller's ARN or the account. The kinds:
    lambda-<status>   a function answered (its x-sample-service header): the stubs answer 503, the handlers never
    missing-token     API Gateway's refusal of an unsigned request, also its answer for a missing route, so
                      never proof alone
    explicit-deny     IAM's refusal of a valid signature "with an explicit deny in a resource-based policy":
                      only a deployed route behind a Deny that matched gives it
    not-authorized    any other refusal that names execute-api:Invoke, such as an implicit deny ("because no
                      identity-based policy allows ..."), or a deny in another kind of policy
    bad-signature     the signature or the token wasn't accepted, so no authorization was decided
    forbidden         403 ForbiddenException, such as for a path that names no stage
    validator         a request validator's 400 "Invalid request body"
    throttled         429
    no-answer         no HTTP answer
    other-<status>    anything else, such as other-404 for a signed request to a path that routes to no method."""
    headers = headers if isinstance(headers, dict) else headers_of(headers)
    headers = {name.lower(): value for name, value in headers.items()}
    if status == 0:
        return "no-answer", f"no answer ({body_text or 'connection failed'})"
    try:
        body = json.loads(body_text)
    except ValueError:
        body = None
    message = str((body.get("message") or body.get("Message") or "") if isinstance(body, dict) else "")
    error_type = headers.get("x-amzn-errortype", "").split(":")[0]
    if headers.get("x-sample-service"):
        error = body.get("error") if isinstance(body, dict) else None
        return f"lambda-{status}", f"{headers['x-sample-service']} answered {status}" + (f" ({error})" if error else "")
    if status == 403 and error_type == "MissingAuthenticationTokenException":
        return "missing-token", "403 MissingAuthenticationTokenException: Missing Authentication Token"
    if status == 403 and IAM_REFUSAL in message:
        prefix = f"403 {error_type or 'AccessDeniedException'}: not authorized to perform execute-api:Invoke"
        if RESOURCE_POLICY_DENY in message:
            return "explicit-deny", f"{prefix}, {RESOURCE_POLICY_DENY}"
        other = re.search(r"with an explicit deny in an? ([a-z -]+?) policy", message)
        why = f"an explicit deny in a {other.group(1)} policy" if other else "no identity-based policy allows it"
        return "not-authorized", f"{prefix} ({why})"
    if status == 403 and error_type in BAD_SIGNATURE:
        return "bad-signature", f"403 {error_type}"
    if status == 403 and error_type == "ForbiddenException":
        return "forbidden", "403 ForbiddenException"
    if status == 400 and message == "Invalid request body":
        return "validator", f"400 {error_type or 'BadRequestException'}: Invalid request body"
    if status == 429:
        return "throttled", "429 throttled"
    detail = f"{status} {error_type}".strip() + (f": {message[:120]}" if message else "")
    return f"other-{status}", detail


# --- SigV4, as botocore signs (botocore.auth.SigV4Auth) -------------------------------------------------------
# The canonical URI is the path with consecutive slashes and dot segments removed, percent-encoded once more
# (so %6E becomes %256E); the request itself keeps the path as written. API Gateway checks such a signature,
# then authorizes and routes the path as sent.

UNSIGNED_HEADERS = frozenset(
    {"baggage", "connection", "expect", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
     "traceparent", "tracestate", "trailer", "transfer-encoding", "upgrade", "user-agent", "x-amzn-trace-id"}
)  # fmt: skip
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def canonical_path(path):
    if not path:
        return "/"
    segments = []
    for part in path.split("/"):
        if part and part != ".":
            if part == "..":
                if segments:
                    segments.pop()
            else:
                segments.append(part)
    first = "/" if path.startswith("/") else ""
    last = "/" if path.endswith("/") and segments else ""
    return quote(first + "/".join(segments) + last, safe="/~")


def canonical_query(query):
    pairs = []
    for pair in query.split("&") if query else []:
        key, _, value = pair.partition("=")
        pairs.append((key, value))
    return "&".join(f"{key}={value}" for key, value in sorted(pairs))


def host_of(parts):
    host = parts.hostname or ""
    if parts.port is not None and parts.port != {"http": 80, "https": 443}.get(parts.scheme):
        host = f"{host}:{parts.port}"
    return host


def sign(method, url, headers, body, credentials, region, service="execute-api", timestamp=None):
    """(headers to send, canonical request, string to sign) for one request. `credentials` holds AccessKeyId,
    SecretAccessKey and, for temporary credentials, SessionToken. The headers include Host."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("an https URL with a host")
    stamp = timestamp or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    date = stamp[:8]
    out = {
        name: value
        for name, value in headers.items()
        if name.lower() not in ("authorization", "x-amz-date", "x-amz-security-token")
    }
    if not any(name.lower() == "host" for name in out):
        out["Host"] = host_of(parts)
    out["X-Amz-Date"] = stamp
    if credentials.get("SessionToken"):
        out["X-Amz-Security-Token"] = credentials["SessionToken"]
    signed = {}
    for name, value in out.items():
        if name.lower() not in UNSIGNED_HEADERS:
            signed.setdefault(name.lower(), []).append(" ".join(str(value).split()))
    names = sorted(signed)
    canonical_headers = "".join(f"{name}:{','.join(signed[name])}\n" for name in names)
    signed_headers = ";".join(names)
    payload = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_path(parts.path),
            canonical_query(parts.query),
            canonical_headers,
            signed_headers,
            payload,
        ]
    )
    scope = f"{date}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
    )
    key = ("AWS4" + credentials["SecretAccessKey"]).encode("utf-8")
    for part in (date, region, service, "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    out["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={credentials['AccessKeyId']}/{scope}, SignedHeaders={signed_headers}, Signature={signature}"
    )
    return out, canonical_request, string_to_sign


def send(method, url, headers, body, timeout=20):
    """(status, headers with lower-case names, body text) of one HTTPS request, with the path as written. Status 0
    when there's no HTTP answer, with the reason as the body."""
    parts = urlsplit(url)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    connection = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout, context=context)
    try:
        connection.request(method, parts.path + (f"?{parts.query}" if parts.query else ""), body=body, headers=headers)
        response = connection.getresponse()
        data = response.read(65536)
        return (
            response.status,
            {name.lower(): value for name, value in response.getheaders()},
            data.decode("utf-8", "replace"),
        )
    except (OSError, http.client.HTTPException) as error:
        return 0, {}, type(error).__name__
    finally:
        connection.close()


# --- Credentials ----------------------------------------------------------------------------------------------


class CredentialError(Exception):
    pass


def aws_cli(args, timeout=90):
    """The JSON that an AWS CLI command prints. The output stays in memory; an error gives its last line."""
    try:
        done = subprocess.run(
            ["aws", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CredentialError(f"aws {' '.join(args[:2])}: {type(error).__name__}") from None
    if done.returncode != 0:
        lines = [line for line in done.stderr.splitlines() if line.strip()] or ["failed"]
        raise CredentialError(f"aws {' '.join(args[:2])}: {lines[-1].strip()[:300]}")
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise CredentialError(f"aws {' '.join(args[:2])}: no JSON") from None


def your_credentials(cli=aws_cli):
    found = cli(["configure", "export-credentials", "--format", "process"])
    if not (isinstance(found, dict) and found.get("AccessKeyId") and found.get("SecretAccessKey")):
        raise CredentialError("aws configure export-credentials: no credentials")
    return {key: found.get(key) for key in ("AccessKeyId", "SecretAccessKey", "SessionToken")}


def assumed_credentials(role_arn, session_name, source_identity=None, cli=aws_cli, sleep=time.sleep, tries=12):
    """(credentials, kept): a 15-minute session of one of the stack's roles. A role that was just created can
    refuse its first AssumeRole calls for a few seconds, so an AccessDenied is tried again, 5 seconds apart.

    A source identity, once set, can't change: when your own session carries one (set by your identity provider,
    or by an earlier role of a chain), STS denies an AssumeRole that sets another, and a session it gives keeps
    yours (IAM User Guide, "Monitor and control actions taken with assumed roles"). So with `source_identity`,
    each refused try is followed by one without it: with a source identity of your own, that session keeps
    yours, which the underwriter roles' trust accepts too (StringLike sts:SourceIdentity "*"), and `kept` is
    True; without one, the trust refuses it as well. STS documents no error text for this case, so only the
    error code counts. To set a source identity, or to carry yours into the role's session, your IAM policy
    needs sts:SetSourceIdentity on the role, and the role's trust allows it."""
    base = [
        "sts",
        "assume-role",
        "--role-arn",
        role_arn,
        "--role-session-name",
        session_name,
        "--duration-seconds",
        "900",
        "--output",
        "json",
    ]
    forms = (
        [([*base, "--source-identity", source_identity], False), (base, True)] if source_identity else [(base, False)]
    )
    errors = {}
    for attempt in range(tries):
        for args, kept in forms:
            try:
                found = cli(args)["Credentials"]
                return {key: found.get(key) for key in ("AccessKeyId", "SecretAccessKey", "SessionToken")}, kept
            except (CredentialError, KeyError, TypeError) as error:
                errors[kept] = str(error) or "aws sts assume-role: no credentials"
                if not kept and "AccessDenied" not in errors[kept]:
                    raise CredentialError(errors[kept]) from None
        if attempt < tries - 1:
            sleep(5)
    message = errors[False]
    if True in errors:
        message += f"; and without --source-identity (which keeps one that your session carries): {errors[True]}"
    raise CredentialError(message)


# --- The stack, as describe-stacks reports it ---------------------------------------------------------------


def stack_view(document):
    """(outputs, parameters) of a `aws cloudformation describe-stacks` document."""
    stack = (document.get("Stacks") or [{}])[0]
    outputs = {item["OutputKey"]: item.get("OutputValue", "") for item in stack.get("Outputs") or []}
    params = {item["ParameterKey"]: item.get("ParameterValue", "") for item in stack.get("Parameters") or []}
    return outputs, params


def arn_parts(arn):
    """(partition, account) of an ARN."""
    fields = arn.split(":")
    return (fields[1], fields[4]) if len(fields) > 5 else ("", "")


def principal_name(arn):
    """The role or user name that an ARN names, without its path: the bureau and the LOS name callers so."""
    match = re.match(r"arn:aws[a-z-]*:sts::\d{12}:assumed-role/([^/]+)/", arn)
    if match:
        return match.group(1)
    return arn.rsplit("/", 1)[-1] if re.match(r"arn:aws[a-z-]*:iam::\d{12}:(role|user)/", arn) else ""


# --- The gate's requests ------------------------------------------------------------------------------------
# Every check is one request with one expected answer, signed by one identity: nobody (unsigned), you (the
# deployer), NoPermissionRole (no permission, named by no resource policy) or DeskUnderwriterRole. An answer to
# an unsigned or NoPermissionRole request that shows authorization passed (anything but a 403 or a 429) means
# the stack is exposed. Requests to routes that a caller may not call carry bodies that fail the route's model,
# so an authorized one stops at the request validator and never reaches a function.

APP = "APP-1001"
NO_SUCH_APP = "APP-9999"
REFUSAL_BODIES = {
    "/v1/reports/{id}/dispute": b'{"gate_check": true}',
    "/v1/reports/{id}/freeze": b'{"gate_check": true}',
    "/v1/applications/{id}/evaluation": b"{}",
    "/v1/applications/{id}/recommendation": b"{}",
    "/v1/applications/{id}/decision": b"{}",
}
POSITIVE = {"stub": ("lambda-503",), "handlers": ("lambda-200", "lambda-404"), "unknown": ("lambda-*",)}
REFUSED = (403, 429, 0)


class Check:
    def __init__(
        self,
        gate,
        label,
        who,
        method,
        api,
        path,
        body=None,
        content_type="application/json",
        expect=(),
        exposure=False,
        unnamed=False,
        then=None,
    ):
        self.gate, self.label, self.who, self.method, self.api, self.path = gate, label, who, method, api, path
        self.body, self.content_type, self.expect = body, content_type if body is not None else None, tuple(expect)
        self.exposure, self.unnamed, self.then = exposure, unnamed, then
        # A positive control (G11) may meet an implicit deny for a few seconds after the stack creates a role's
        # policy (IAM propagation): it is tried again then. Refusal checks never are.
        self.settle = gate == "G11"


def routing_variants(path):
    """The forms of a path that API Gateway routes to the same method (as measured in our test account): as
    written, with a double slash after the stage, which authorization also normalizes, and with one or two
    trailing slashes, which it keeps."""
    rest = path.removeprefix(f"/{STAGE}")
    return [path, f"/{STAGE}/{rest}", f"{path}/", f"{path}//"]


def route_path(template, app=APP):
    return f"/{STAGE}" + template.replace("{id}", app)


def gate_plan(phase, code, deployer_name=""):
    """The checks of one phase. `code` maps bureau and los to stub, handlers or unknown.
    gate      G9, G9b, G10, G11, G12, G13 and G14: before the handlers are installed, and in `check`
    handlers  G11 again, once the handlers are installed: they answer for themselves
    loaded    G11's 200s once the data is loaded"""
    checks, add = [], lambda *args, **kw: checks.append(Check(*args, **kw))
    lambda_403 = ("lambda-403",) if code.get("los") == "handlers" else ()
    if phase in ("gate", "handlers"):
        add("G11", "you: GET bureau /sample/v1/subscriber reaches the bureau's function", "deployer", "GET", "bureau",
            "/sample/v1/subscriber", expect=POSITIVE[code["bureau"]])  # fmt: skip
        no_such = {"stub": ("lambda-503",), "handlers": ("lambda-404",), "unknown": ("lambda-*",)}[code["los"]]
        add("G11", f"you: POST los .../{NO_SUCH_APP}/evaluation reaches the LOS's function (no such application, no write)",
            "deployer", "POST", "los", route_path("/v1/applications/{id}/evaluation", NO_SUCH_APP),
            b'{"amount_usd": 12000}', expect=no_such)  # fmt: skip
        add("G11", f"DeskUnderwriterRole: GET los /sample/v1/applications/{APP} reaches the LOS's function", "desk", "GET",
            "los", route_path("/v1/applications/{id}"), expect=POSITIVE[code["los"]])  # fmt: skip
    if phase == "loaded":
        add("G11", "you: GET bureau /sample/v1/subscriber answers the lender's profile", "deployer", "GET", "bureau",
            "/sample/v1/subscriber", expect=("lambda-200",), then=("signed_by", deployer_name))  # fmt: skip
        add("G11", f"DeskUnderwriterRole: GET los /sample/v1/applications/{APP} answers the record", "desk", "GET", "los",
            route_path("/v1/applications/{id}"), expect=("lambda-200",), then=("no_identity", None))  # fmt: skip
    if phase != "gate":
        return checks
    for api, method, template, callers in ROUTES:
        path, body = route_path(template), REFUSAL_BODIES.get(template)
        add("G9", f"unsigned {method} {api} {path}: Missing Authentication Token", "unsigned", method, api, path, body,
            expect=("missing-token",), exposure=True)  # fmt: skip
        for variant in routing_variants(path):
            add("G10", f"NoPermissionRole {method} {api} {variant}: the gate's explicit deny", "no-permission", method, api,
                variant, body, expect=("explicit-deny",), exposure=True)  # fmt: skip
        if "deployer" not in callers:
            for variant in routing_variants(path):
                add("G12", f"you, on a route that isn't yours: {method} {api} {variant}: explicit deny", "deployer", method,
                    api, variant, body, expect=("explicit-deny",), unnamed=True)  # fmt: skip
        if "desk" not in callers:
            add("G12", f"DeskUnderwriterRole, on a route that isn't its: {method} {api} {path}: explicit deny", "desk",
                method, api, path, body, expect=("explicit-deny",), unnamed=True)  # fmt: skip
    add("G9b", "unsigned GET bureau /sample/v1/nothing, a missing route: the same 403, so G9 alone proves nothing",
        "unsigned", "GET", "bureau", "/sample/v1/nothing", expect=("missing-token",), exposure=True)  # fmt: skip
    decision, dispute = route_path("/v1/applications/{id}/decision"), route_path("/v1/reports/{id}/dispute")
    # Paths that route to no method: OnlyNamedCallers still refuses them to an identity it doesn't name.
    for api, method, path, body in (
        ("bureau", "GET", "/sample///v1/subscriber", None),
        ("bureau", "GET", "/sample/v1/./subscriber", None),
        ("bureau", "GET", "/sample/v1/x/../subscriber", None),
        ("bureau", "GET", "/sample/v1/%73ubscriber", None),
        ("los", "POST", decision.replace("/decision", "//decision"), b"{}"),
        ("los", "POST", decision.replace("/decision", "/decisio%6E"), b"{}"),
    ):
        add("G10", f"NoPermissionRole {method} {api} {path}: the gate's explicit deny", "no-permission", method, api, path,
            body, expect=("explicit-deny",), exposure=True)  # fmt: skip
    # Your requests to path variants of the routes that aren't yours, which route to no method: refused, or no
    # route; never a function's answer, except the LOS's own 403 once the handlers are in.
    for api, path, accepted in (
        ("los", decision.replace("/decision", "//decision"), lambda_403),
        ("los", decision.replace("/decision", "/decisio%6E"), lambda_403),
        ("los", decision.replace("/decision", "/./decision"), lambda_403),
        ("los", decision.replace("/decision", f"/../{APP}/decision"), lambda_403),
        ("los", f"/{STAGE}///" + decision.removeprefix(f"/{STAGE}/"), lambda_403),
        ("bureau", dispute.replace("/dispute", "//dispute"), ()),
        ("bureau", dispute.replace("/dispute", "/disput%65"), ()),
    ):
        body = b"{}" if api == "los" else REFUSAL_BODIES["/v1/reports/{id}/dispute"]
        add("G13", f"you: POST {api} {path}: refused or no route, never a function's answer", "deployer", "POST", api, path,
            body, expect=("explicit-deny", "other-404", *accepted), unnamed=True)  # fmt: skip
    evaluation, recommendation = (
        route_path("/v1/applications/{id}/evaluation"),
        route_path("/v1/applications/{id}/recommendation"),
    )
    extra, text_amount = b'{"amount_usd": 12000, "extra": 1}', b'{"amount_usd": "12000"}'
    approve = b'{"decision": "approve", "amount_usd": 12000, "memo": "gate check", "session_id": "gate-check", "prepared_for": "gate-check"}'
    for label, path, body, content_type in (
        ("an extra field, as application/json", evaluation, extra, "application/json"),
        ("an extra field, with no Content-Type ($default model)", evaluation, extra, None),
        ("an extra field, as text/plain ($default model)", evaluation, extra, "text/plain"),
        ("a string amount, as application/json", evaluation, text_amount, "application/json"),
        ("a string amount, with no Content-Type", evaluation, text_amount, None),
        ("decision approve on /recommendation, as application/json", recommendation, approve, "application/json"),
        ("decision approve on /recommendation, with no Content-Type", recommendation, approve, None),
    ):
        check = Check("G14", f"you: POST los {path} with {label}: the validator's 400", "deployer", "POST", "los", path, body,
                      expect=("validator",))  # fmt: skip
        check.content_type = content_type
        checks.append(check)
    return checks


def accepts(expect, kind):
    return any(fnmatch.fnmatchcase(kind, pattern) for pattern in expect)


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


ROLE_NAMES = {"no-permission": "NoPermissionRole", "desk": "DeskUnderwriterRole", "senior": "SeniorUnderwriterRole"}


class Gate:
    """Runs the checks in one process: it obtains each identity's credentials once, paces the requests below
    the stages' throttling (10 a second), and prints one line per check, PASS or FAIL, a label and the evidence,
    separated by tabs; an INFO line, which is no check, when an underwriter role's session keeps the source
    identity that your session carries (assumed_credentials). The last line is SUMMARY and a JSON object."""

    def __init__(
        self,
        stack,
        region,
        session_name="services-check",
        source_identity="",
        cli=aws_cli,
        sender=send,
        sleep=time.sleep,
        out=sys.stdout,
    ):
        outputs, _params = stack_view(stack)
        self.urls = {"bureau": outputs.get("BureauUrl", ""), "los": outputs.get("LosUrl", "")}
        self.roles = {"no-permission": outputs.get("NoPermissionRoleArn", ""), "desk": outputs.get("DeskUnderwriterRoleArn", ""),
                      "senior": outputs.get("SeniorUnderwriterRoleArn", "")}  # fmt: skip
        for api, url in self.urls.items():
            if not re.fullmatch(
                rf"https://[a-z0-9]{{10}}\.execute-api\.[a-z0-9-]+\.amazonaws\.com(\.cn)?/{STAGE}", url
            ):
                raise ValueError(f"the stack's {api} URL output isn't an execute-api URL of stage {STAGE}")
        self.region, self.session_name, self.source_identity = region, session_name, source_identity
        self.cli, self.sender, self.sleep, self.out = cli, sender, sleep, out
        self.credentials, self.problems, self.warm, self.cold, self.last = {}, {}, set(), set(), 0.0
        self.kept, self.told = set(), set()
        self.failed = self.ran = 0
        self.exposed = self.authorized_unnamed = False

    def identity(self, who):
        if who == "unsigned" or who in self.credentials:
            return self.credentials.get(who)
        if who in self.problems:
            raise CredentialError(self.problems[who])
        try:
            if who == "deployer":
                found = your_credentials(self.cli)
            else:
                # NoPermissionRole needs no source identity; its session keeps one that yours carries.
                given = None if who == "no-permission" else self.source_identity
                found, kept = assumed_credentials(self.roles[who], self.session_name, given, self.cli, self.sleep)
                if kept:
                    self.kept.add(who)
        except CredentialError as error:
            self.problems[who] = str(error)
            raise
        self.credentials[who] = found
        return found

    def tell_kept(self):
        """An INFO line for each underwriter role whose session keeps your source identity, once."""
        for who in sorted(self.kept - self.told):
            self.told.add(who)
            self.line("INFO", f"{ROLE_NAMES[who]}'s session",
                      f"STS refused the source identity {self.source_identity}: your session carries one already, which "
                      "the role's session keeps, and which its trust accepts too")  # fmt: skip

    def request(self, check):
        url = self.urls[check.api] + check.path.removeprefix(f"/{STAGE}")
        credentials = self.identity(check.who)
        for attempt in range(12):
            wait = 0.15 - (time.monotonic() - self.last)
            if wait > 0:
                self.sleep(wait)
            headers = {"Content-Type": check.content_type} if check.content_type else {}
            if credentials:
                headers, _, _ = sign(check.method, url, headers, check.body, credentials, self.region)
            status, answer_headers, text = self.sender(check.method, url, headers, check.body)
            self.last = time.monotonic()
            kind, detail = classify(status, answer_headers, text)
            if kind == "bad-signature" and credentials and check.who not in self.warm | self.cold:
                if attempt < 11:
                    self.sleep(5)  # a new role's session can be refused for a few seconds
                    continue
                self.cold.add(check.who)  # a minute of refusals: no more waiting for this identity
            if kind == "not-authorized" and check.settle and attempt < 6:
                self.sleep(5)
                continue
            if kind in ("throttled", "no-answer") and attempt < 3:
                self.sleep(2**attempt)
                continue
            if kind != "bad-signature":
                self.warm.add(check.who)
            return status, kind, detail, text
        return status, kind, detail, text

    def line(self, status, label, detail):
        self.out.write(f"{status}\t{label}\t{detail}\n".replace("\r", " "))
        self.out.flush()

    def run(self, checks):
        for check in checks:
            self.ran += 1
            label = f"{check.gate} {check.label}"
            try:
                status, kind, detail, text = self.request(check)
            except CredentialError as error:
                self.failed += 1
                self.line("FAIL", label, f"couldn't sign as {check.who}: {error}")
                continue
            self.tell_kept()
            ok = accepts(check.expect, kind)
            problem = None if ok else f"{detail} (expected: {' or '.join(check.expect)})"
            if ok and check.then:
                problem = self.after(check, text)
            if kind == "bad-signature":
                problem = f"{detail}: no authorization was decided, so this proves nothing"
            if status not in REFUSED and check.exposure:
                self.exposed = True
                problem = f"EXPOSED: authorization passed ({detail})"
            elif status not in REFUSED and check.unnamed and not ok:
                self.authorized_unnamed = True
            if problem:
                self.failed += 1
                self.line("FAIL", label, problem)
            else:
                self.line("PASS", label, detail)
        summary = {"checks": self.ran, "failed": self.failed, "exposed": self.exposed,
                   "authorized_unnamed": self.authorized_unnamed, "routes": len(ROUTES)}  # fmt: skip
        self.out.write("SUMMARY\t" + json.dumps(summary, sort_keys=True) + "\n")
        return summary

    @staticmethod
    def after(check, text):
        try:
            body = json.loads(text)
        except ValueError:
            return "the answer isn't JSON"
        what, value = check.then
        if what == "signed_by" and body.get("signed_by") != value:
            return f"signed_by isn't your role or user name: {body.get('signed_by')!r}"
        if what == "no_identity":
            found = sorted({key for key in walk_keys(body) if key in ("applicant", "name", "id_number", "id_type")})
            if found:
                return f"the record holds {', '.join(found)}"
        return None


def call(
    stack,
    region,
    who,
    method,
    api,
    path,
    body=None,
    content_type=None,
    session_name="services-check",
    source_identity="",
    gate=None,
):
    """One request to one of the APIs, signed as you or as one of the stack's roles: {status, kind, detail, body,
    source_identity_kept}. The credentials stay in this process, as the gate's do. source_identity_kept is true
    when the underwriter role's session keeps the source identity that your session carries, in place of
    `source_identity`, which STS refused (assumed_credentials)."""
    if not re.fullmatch(rf"/{STAGE}/[A-Za-z0-9._~%/;@-]*", path):
        raise ValueError(f"a path of stage {STAGE}, such as /{STAGE}/v1/applications/APP-1001")
    gate = gate or Gate(stack, region, session_name=session_name, source_identity=source_identity)
    check = Check("call", "call", who, method, api, path, body)
    check.content_type = content_type if body is not None else None
    status, kind, detail, text = gate.request(check)
    try:
        answer = json.loads(text)
    except ValueError:
        answer = text[:2000]
    return {"status": status, "kind": kind, "detail": detail, "body": answer, "source_identity_kept": who in gate.kept}


# --- What AWS reports about the stack -----------------------------------------------------------------------


def check_outputs(document, region):
    """Problems with the stack's outputs (G1)."""
    outputs, params = stack_view(document)
    problems = [f"no output {name}" for name in OUTPUTS if not outputs.get(name)]
    if problems:
        return problems
    deployer = params.get("DeployerPrincipalArn", "")
    partition, account = arn_parts(deployer)
    for prefix in ("Bureau", "Los"):
        api_id, host, url = outputs[f"{prefix}ApiId"], outputs[f"{prefix}Host"], outputs[f"{prefix}Url"]
        if not re.fullmatch(rf"{re.escape(api_id)}\.execute-api\.{re.escape(region)}\.amazonaws\.com(\.cn)?", host):
            problems.append(f"{prefix}Host isn't {api_id}'s execute-api host in {region}")
        if url != f"https://{host}/{STAGE}":
            problems.append(f"{prefix}Url isn't https://{prefix}Host/{STAGE}")
    for name in ("DeskUnderwriterRoleArn", "SeniorUnderwriterRoleArn", "NoPermissionRoleArn"):
        if not re.fullmatch(rf"arn:{partition}:iam::{account}:role/\S+", outputs[name]):
            problems.append(f"{name} isn't a role of this account")
    if outputs["NamedGatewayRole"] != (params.get("GatewayRoleArn") or "none"):
        problems.append("NamedGatewayRole isn't the GatewayRoleArn parameter")
    if not re.fullmatch(r"[0-9a-f]{8}", outputs["DeploymentHash"]):
        problems.append("DeploymentHash isn't 8 hex digits")
    return problems


def check_methods(api, document):
    """Problems with an API's methods (`aws apigateway get-resources --embed methods`), and their count (G2)."""
    found, problems = set(), []
    for resource in document.get("items", []):
        for method, spec in (resource.get("resourceMethods") or {}).items():
            route = f"{method} {resource.get('path')}"
            found.add(route)
            if spec.get("authorizationType") != "AWS_IAM":
                problems.append(f"{route}: authorization {spec.get('authorizationType')}, not AWS_IAM")
            if spec.get("apiKeyRequired") is not False:
                problems.append(f"{route}: apiKeyRequired isn't false")
            if not spec.get("requestValidatorId"):
                problems.append(f"{route}: no request validator")
    expected = {f"{method} {path}" for name, method, path, _ in ROUTES if name == api}
    if found != expected:
        problems.append(f"methods {sorted(found)}, expected {sorted(expected)}")
    return problems, len(found)


def check_api(document, params):
    """Problems with an API's settings (G3): the TLS policy and access mode as the stack sets them, REGIONAL, and
    the default endpoint on. The API's status is reported, not judged."""
    problems = []
    if document.get("securityPolicy") != params.get("TlsPolicy"):
        problems.append(f"securityPolicy {document.get('securityPolicy')}, not the stack's {params.get('TlsPolicy')}")
    if document.get("endpointAccessMode") != params.get("EndpointAccessMode"):
        problems.append(
            f"endpointAccessMode {document.get('endpointAccessMode')}, not the stack's {params.get('EndpointAccessMode')}"
        )
    if (document.get("endpointConfiguration") or {}).get("types") != ["REGIONAL"]:
        problems.append("not a REGIONAL endpoint")
    if document.get("disableExecuteApiEndpoint"):
        problems.append("the execute-api endpoint is disabled")
    return problems


def check_stage(document):
    """Problems with a stage (`aws apigateway get-stage`): throttled, no execution logging, no access logs (G4)."""
    settings = (document.get("methodSettings") or {}).get("*/*") or {}
    problems = []
    want = {
        "throttlingRateLimit": 10,
        "throttlingBurstLimit": 20,
        "loggingLevel": "OFF",
        "dataTraceEnabled": False,
        "metricsEnabled": False,
    }
    for key, value in want.items():
        if settings.get(key) != value:
            problems.append(f"methodSettings */* {key} is {settings.get(key)!r}, not {value!r}")
    if document.get("stageName") != STAGE:
        problems.append(f"stage {document.get('stageName')!r}, not {STAGE}")
    if document.get("accessLogSettings"):
        problems.append("access logging is on")
    if document.get("tracingEnabled"):
        problems.append("X-Ray tracing is on")
    return problems


def parse_policy(value):
    """A policy that API Gateway or Lambda returns as a JSON string, sometimes with its quotes escaped once more."""
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return json.loads(json.loads(f'"{value}"'))


def as_list(value):
    return value if isinstance(value, list) else [] if value is None else [value]


def policy_model(api, principals, apps):
    """The statements of an API's resource policy, as the template writes them, with resources in the short
    execute-api:/<stage>/<VERB>/<path> form. `principals` maps deployer, gateway (empty until named), desk and
    senior to ARNs, and root to the account root."""
    agents = [principals["deployer"]] + ([principals["gateway"]] if principals.get("gateway") else [])
    people = [principals["desk"], principals["senior"]]

    def statement(sid, effect, resources, operator, arns):
        who = {"AWS": principals["root"]} if effect == "Allow" else "*"
        return {"Sid": sid, "Effect": effect, "Principal": who, "Action": "execute-api:Invoke",
                "Resource": [f"execute-api:{r}" for r in resources], "Condition": {operator: {"aws:PrincipalArn": arns}}}  # fmt: skip

    if api == "bureau":
        reads = [f"/{STAGE}/GET/v1/subscriber"] + [f"/{STAGE}/GET/v1/reports/{app}" for app in apps]
        return [
            statement("AgentReads", "Allow", reads, "ArnEquals", agents),
            statement("OnlyNamedCallers", "Deny", ["/*"], "ArnNotEquals", agents),
            statement("ReadOnly", "Deny", ["/*/POST/*", "/*/PUT/*", "/*/PATCH/*", "/*/DELETE/*"], "ArnEquals", agents),
        ]
    reviews = [
        f"/{STAGE}/POST/v1/applications/{app}/{route}" for app in apps for route in ("evaluation", "recommendation")
    ]
    decisions = [f"/{STAGE}/POST/v1/applications/{app}/decision" for app in apps] + [
        f"/{STAGE}/GET/v1/applications/{app}" for app in apps
    ]
    return [
        statement("AgentReviewCalls", "Allow", reviews, "ArnEquals", agents),
        statement("UnderwriterCalls", "Allow", decisions, "ArnEquals", people),
        statement("OnlyNamedCallers", "Deny", ["/*"], "ArnNotEquals", agents + people),
        statement(
            "AgentOnlyRoutes",
            "Deny",
            ["/*/*/v1/applications/*/evaluation*", "/*/*/v1/applications/*/recommendation*"],
            "ArnNotEquals",
            agents,
        ),
        statement(
            "HumanOnlyRoutes",
            "Deny",
            ["/*/*/v1/applications/*/decision*", "/*/GET/v1/applications/*"],
            "ArnNotEquals",
            people,
        ),
    ]


def normalized(statement, api_arn):
    """A statement in one form for comparing: lists sorted, short resources expanded, condition keys lower case."""

    def expand(resource):
        return api_arn + resource.removeprefix("execute-api:") if resource.startswith("execute-api:") else resource

    principal = statement.get("Principal")
    if isinstance(principal, dict):
        principal = {key: sorted(as_list(value)) for key, value in principal.items()}
    conditions = {
        operator: {key.lower(): sorted(as_list(value)) for key, value in block.items()}
        for operator, block in (statement.get("Condition") or {}).items()
    }
    return {
        "Sid": statement.get("Sid"),
        "Effect": statement.get("Effect"),
        "Principal": principal,
        "Action": sorted(as_list(statement.get("Action"))),
        "Resource": sorted(expand(resource) for resource in as_list(statement.get("Resource"))),
        "Condition": conditions,
    }


def stack_principals(document):
    outputs, params = stack_view(document)
    partition, account = arn_parts(params.get("DeployerPrincipalArn", ""))
    gateway = params.get("GatewayRoleArn") or ""
    return {"deployer": params.get("DeployerPrincipalArn", ""), "gateway": gateway, "desk": outputs.get("DeskUnderwriterRoleArn", ""),
            "senior": outputs.get("SeniorUnderwriterRoleArn", ""), "root": f"arn:{partition}:iam::{account}:root"}  # fmt: skip


def check_resource_policy(api, document, stack, region):
    """Problems with an API's live resource policy (`aws apigateway get-rest-api`) (G5): its statements must be the
    template's, exactly, for the stack's principals; no Allow for every principal; every Deny for every principal
    conditioned on aws:PrincipalArn."""
    if not document.get("policy"):
        return ["the API has no resource policy"]
    outputs, _ = stack_view(stack)
    principals = stack_principals(stack)
    partition, account = arn_parts(principals["deployer"])
    api_id = outputs.get("BureauApiId" if api == "bureau" else "LosApiId", "")
    api_arn = f"arn:{partition}:execute-api:{region}:{account}:{api_id}"
    live = parse_policy(document["policy"]).get("Statement", [])
    problems = []
    for statement in live:
        sid, principal = statement.get("Sid", "?"), statement.get("Principal")
        everyone = principal == "*" or (isinstance(principal, dict) and "*" in as_list(principal.get("AWS")))
        keys = {key.lower() for block in (statement.get("Condition") or {}).values() for key in block}
        if statement.get("Effect") == "Allow" and everyone:
            problems.append(f"{sid}: an Allow for every principal")
        if everyone and "aws:principalarn" not in keys:
            problems.append(f"{sid}: a statement for every principal without an aws:PrincipalArn condition")
    want = {s["Sid"]: normalized(s, api_arn) for s in policy_model(api, principals, application_ids())}
    have = {s.get("Sid"): normalized(s, api_arn) for s in live}
    if sorted(have) != sorted(want):
        problems.append(f"Sids {sorted(str(s) for s in have)}, expected {sorted(want)}")
    for sid in sorted(set(want) & set(have)):
        if have[sid] != want[sid]:
            differs = [key for key in want[sid] if have[sid].get(key) != want[sid][key]]
            problems.append(f"{sid}: {', '.join(differs)} differ from the template's")
    return problems


def check_lambda_policy(document, api, api_id, region, account, partition="aws"):
    """Problems with a function's resource policy (`aws lambda get-policy`), and its statement count (G6): only its
    own API's two permissions, each for API Gateway with this stage's SourceArn and SourceAccount."""
    statements, problems = parse_policy(document.get("Policy", "{}")).get("Statement", []), []
    prefix = f"arn:{partition}:execute-api:{region}:{account}:{api_id}/{STAGE}/"
    expected = (
        {prefix + "GET/v1/*", prefix + "POST/v1/reports/*"}
        if api == "bureau"
        else {prefix + "GET/v1/applications/*", prefix + "POST/v1/applications/*"}
    )
    found = set()
    for statement in statements:
        sid = statement.get("Sid", "?")
        conditions = {
            key.lower(): value for block in (statement.get("Condition") or {}).values() for key, value in block.items()
        }
        if statement.get("Effect") != "Allow" or statement.get("Principal") != {"Service": "apigateway.amazonaws.com"}:
            problems.append(f"{sid}: not an Allow for API Gateway alone")
        if statement.get("Action") != "lambda:InvokeFunction":
            problems.append(f"{sid}: an action other than lambda:InvokeFunction")
        if conditions.get("aws:sourceaccount") != account:
            problems.append(f"{sid}: no SourceAccount of this account")
        found.add(conditions.get("aws:sourcearn"))
    if found != expected:
        problems.append(f"SourceArns {sorted(str(s) for s in found)}, expected {sorted(expected)}")
    return problems, len(statements)


def tls11_check(host, port=443, timeout=10):
    """(PASS|SKIP|FAIL, detail) of a handshake capped at TLS 1.1 (G3), with certificate checks off: it sends no request."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
            context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_1
            context.set_ciphers("DEFAULT:@SECLEVEL=0")
    except (ValueError, ssl.SSLError) as error:
        return "SKIP", f"this machine can't offer TLS 1.1 ({type(error).__name__})"
    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            return "FAIL", f"the API accepted {tls.version()}"
    except ssl.SSLError as error:
        reason = str(getattr(error, "reason", None) or error)
        if "NO_PROTOCOLS_AVAILABLE" in reason.upper() or "NO PROTOCOLS AVAILABLE" in reason.upper():
            return "SKIP", "this machine can't offer TLS 1.1"
        return "PASS", f"refused ({reason})"
    except OSError as error:
        return "FAIL", f"couldn't connect ({type(error).__name__})"


# --- The Box gateway's policy file (agentcore/credit-apis-policy.json) ----------------------------------------


def gateway_policy(part, partition, region, account, bureau_api_id, los_api_id, template=GATEWAY_POLICY_TEMPLATE):
    """The gateway role's route policy, rendered from iam/gateway-credit-apis.json. Part 1 (03_services.sh
    connect) keeps the lender's profile among the bureau's routes and drops LoanSystemReviewCalls; Part 2
    (06_add_tools.sh) keeps every statement. Both keep the two Deny statements."""
    values = {
        "__PARTITION__": partition,
        "__REGION__": region,
        "__ACCOUNT__": account,
        "__BUREAU_API_ID__": bureau_api_id,
        "__LOS_API_ID__": los_api_id,
    }
    patterns = {"__PARTITION__": r"aws(-[a-z]+)*", "__REGION__": r"[a-z]{2}(-[a-z]+)+-\d", "__ACCOUNT__": r"\d{12}",
                "__BUREAU_API_ID__": r"[a-z0-9]{10}", "__LOS_API_ID__": r"[a-z0-9]{10}"}  # fmt: skip
    for key, value in values.items():
        if not re.fullmatch(patterns[key], value or ""):
            raise ValueError(f"{key.strip('_').lower().replace('_', ' ')} {value!r} isn't valid")
    text = template.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(key, value)
    if re.search(r"__[A-Z_]+__", text):
        raise ValueError("the policy template has a placeholder that this tool doesn't fill")
    document = json.loads(text)
    statements = {statement["Sid"]: statement for statement in document["Statement"]}
    if list(statements) != GATEWAY_POLICY_SIDS:
        raise ValueError(f"the policy template's Sids are {list(statements)}, not {GATEWAY_POLICY_SIDS}")
    apps = application_ids()
    named = lambda sid: sorted({m for r in as_list(statements[sid]["Resource"]) for m in re.findall(r"APP-\d{4}", r)})
    for sid in ("BureauReads", "LoanSystemReviewCalls"):
        if named(sid) != apps:
            raise ValueError(f"{sid} names {named(sid)}, not the applications with a permissible purpose {apps}")
    if part == 1:
        statements["BureauReads"]["Resource"] = [
            r for r in as_list(statements["BureauReads"]["Resource"]) if r.endswith("/GET/v1/subscriber")
        ]
        del statements["LoanSystemReviewCalls"]
    document["Statement"] = list(statements.values())
    return document


def gateway_policy_for(stack, part, region):
    outputs, params = stack_view(stack)
    partition, account = arn_parts(params.get("DeployerPrincipalArn", ""))
    return gateway_policy(part, partition, region, account, outputs.get("BureauApiId", ""), outputs.get("LosApiId", ""))


def carries_gateway_policy(documents, stack, region):
    """Whether one of a role's inline policy documents (`aws iam get-role-policy`) is the gateway policy for this
    stack's APIs: the subscriber route among BureauReads, and both Deny statements exactly."""
    want = {s["Sid"]: s for s in gateway_policy_for(stack, 1, region)["Statement"]}
    for document in documents:
        policy = parse_policy(document.get("PolicyDocument", document))
        have = {s.get("Sid"): s for s in as_list(policy.get("Statement"))}
        reads = have.get("BureauReads") or {}
        ok = reads.get("Effect") == "Allow" and set(as_list(want["BureauReads"]["Resource"])) <= set(
            as_list(reads.get("Resource"))
        )
        for sid in ("NeverFinalDecisions", "NeverBureauWrites"):
            got = have.get(sid) or {}
            ok = (
                ok
                and got.get("Effect") == "Deny"
                and sorted(as_list(got.get("Resource"))) == sorted(as_list(want[sid]["Resource"]))
            )
        if ok:
            return True
    return False


# --- The Box profile's bureau entry, and the gateway's additionalPolicies ----------------------------------

BUREAU_BEGIN = "# strands-box-sample: bureau (Part 1), added by scripts/03_services.sh connect. `03_services.sh remove` takes it out."
BUREAU_END = "# strands-box-sample: end of the bureau (Part 1)"
HOST = re.compile(r"[a-z0-9]{10}\.execute-api\.[a-z0-9-]+\.amazonaws\.com(\.cn)?")


def bureau_block(host):
    return (
        f"{BUREAU_BEGIN}\n"
        "# The synthetic credit bureau. Box signs each request to this host with aws://: under agentcore dev with\n"
        "# your AWS identity; on AgentCore Runtime build routes the host to the Box gateway, whose role signs it.\n"
        "[egress.bureau]\n"
        f'destinations = ["{host}"]\n'
        'secret.ref = "aws://"\n'
        f"{BUREAU_END}\n"
    )


def profile_bureau(mode, path, host=None):
    """Adds, removes or checks the bureau's entry in the Box profile, between the sample's marker lines. Exit
    status: 0 as asked (or already so), 1 absent (check), 10 added, 14 replaced or ours with another host,
    12 the profile has a bureau entry that the sample didn't write, 13 the edit wouldn't read as TOML."""
    if mode != "remove" and (host is None or not HOST.fullmatch(host)):
        raise ValueError(f"{host!r} isn't an execute-api host")
    text = Path(path).read_text(encoding="utf-8")
    ours = re.compile(
        r"^" + re.escape(BUREAU_BEGIN) + r".*?^" + re.escape(BUREAU_END) + r"[^\n]*(?:\n|$)",
        flags=re.MULTILINE | re.DOTALL,
    )
    found = ours.search(text)
    base = ours.sub("", text, count=1) if found else text
    try:
        if "bureau" in (tomllib.loads(base).get("egress") or {}):
            return 12
    except tomllib.TOMLDecodeError:
        return 13
    if mode == "remove":
        if found:
            Path(path).write_text(base.rstrip("\n") + "\n", encoding="utf-8")
        return 0
    block = bureau_block(host)
    if mode == "check":
        return 0 if found and found.group(0) == block else 14 if found else 1
    if found and found.group(0) == block:
        return 0
    new = base.rstrip("\n") + "\n\n" + block
    try:
        bureau = tomllib.loads(new).get("egress", {}).get("bureau", {})
    except tomllib.TOMLDecodeError:
        return 13
    if bureau.get("destinations") != [host] or bureau.get("secret", {}).get("ref") != "aws://":
        return 13
    Path(path).write_text(new, encoding="utf-8")
    return 14 if found else 10


def gateway_policies(mode, path, gateway, entry):
    """Adds, removes or checks an entry of the Box gateway's additionalPolicies in agentcore.json. Exit status:
    0 as asked (or already so), 1 not listed (check), 10 added, 2 no such gateway, 3 the gateway has an
    executionRoleArn, to which the CDK library can't attach a policy."""
    raw = Path(path).read_text(encoding="utf-8")
    spec = json.loads(raw)
    found = [g for g in spec.get("agentCoreGateways") or [] if g.get("name") == gateway]
    if not found:
        return 2
    target = found[0]
    listed = list(target.get("additionalPolicies") or [])
    if mode == "check":
        return 0 if entry in listed else 1
    if mode == "add":
        if entry in listed:
            return 0
        if target.get("executionRoleArn"):
            return 3
        target["additionalPolicies"] = listed + [entry]
        status = 10
    else:
        if entry not in listed:
            return 0
        listed.remove(entry)
        if listed:
            target["additionalPolicies"] = listed
        else:
            target.pop("additionalPolicies", None)
        status = 0
    Path(path).write_text(
        json.dumps(spec, indent=2, ensure_ascii=False) + ("\n" if raw.endswith("\n") else ""), encoding="utf-8"
    )
    return status


# --- The command line -----------------------------------------------------------------------------------------


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("render")
    p.add_argument("out")
    p.add_argument("--param", action="append", default=[])
    p = sub.add_parser("package")
    p.add_argument("out_dir")
    for name in ("seed-items", "reset-requests", "seed-requests"):
        p = sub.add_parser(name)
        if name == "reset-requests":
            p.add_argument("bureau_scan")
            p.add_argument("los_scan")
        p.add_argument("--bureau-table", required=True)
        p.add_argument("--los-table", required=True)
        p.add_argument("--app", action="append")
    sub.add_parser("routes")
    sub.add_parser("application-ids")
    p = sub.add_parser("classify")
    p.add_argument("status", type=int)
    p.add_argument("headers")
    p.add_argument("body")
    p = sub.add_parser("gate")
    p.add_argument("phase", choices=("gate", "handlers", "loaded"))
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--bureau-code", choices=tuple(POSITIVE), required=True)
    p.add_argument("--los-code", choices=tuple(POSITIVE), required=True)
    p.add_argument("--deployer-name", default="")
    p.add_argument("--source-identity", default="")
    p = sub.add_parser("call")
    p.add_argument("method", choices=("GET", "POST"))
    p.add_argument("api", choices=("bureau", "los"))
    p.add_argument("path")
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--as", dest="who", choices=("deployer", "desk", "senior", "no-permission"), required=True)
    p.add_argument("--body", help="a file with the JSON body")
    p.add_argument("--session-name", default="services-check")
    p.add_argument("--source-identity", default="")
    p = sub.add_parser("check-outputs")
    p.add_argument("stack")
    p.add_argument("--region", required=True)
    p = sub.add_parser("check-methods")
    p.add_argument("api", choices=("bureau", "los"))
    p.add_argument("file")
    p = sub.add_parser("check-api")
    p.add_argument("file")
    p.add_argument("--stack", required=True)
    p = sub.add_parser("check-stage")
    p.add_argument("file")
    p = sub.add_parser("check-resource-policy")
    p.add_argument("api", choices=("bureau", "los"))
    p.add_argument("file")
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p = sub.add_parser("check-lambda-policy")
    p.add_argument("api", choices=("bureau", "los"))
    p.add_argument("file")
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p = sub.add_parser("tls-check")
    p.add_argument("host")
    p = sub.add_parser("gateway-policy")
    p.add_argument("--part", type=int, choices=(1, 2), required=True)
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p = sub.add_parser("gateway-role-check")
    p.add_argument("documents", nargs="*")
    p.add_argument("--stack", required=True)
    p.add_argument("--region", required=True)
    p = sub.add_parser("profile-bureau")
    p.add_argument("mode", choices=("add", "remove", "check"))
    p.add_argument("profile")
    p.add_argument("host", nargs="?")
    p = sub.add_parser("gateway-policies")
    p.add_argument("mode", choices=("add", "remove", "check"))
    p.add_argument("agentcore_json")
    p.add_argument("gateway")
    p.add_argument("entry")
    args = parser.parse_args(argv)

    def read_json(path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def report(problems, ok):
        print("; ".join(problems) if problems else ok)
        return 1 if problems else 0

    if args.command == "render":
        try:
            params = dict(item.split("=", 1) for item in args.param)
            text, digest = render(params)
        except (ValueError, OSError) as error:
            print(f"the template doesn't render: {error}", file=sys.stderr)
            return 2
        Path(args.out).write_text(text, encoding="utf-8")
        size = len(text.encode("utf-8"))
        print(json.dumps({"bytes": size, "limit": MAX_TEMPLATE_BYTES, "hash": digest}))
        return 0 if size <= MAX_TEMPLATE_BYTES else 1
    if args.command == "package":
        out_dir, packages = Path(args.out_dir), {}
        out_dir.mkdir(parents=True, exist_ok=True)
        template_text = TEMPLATE.read_text(encoding="utf-8")
        for api, (output, logical, name) in FUNCTIONS.items():
            data, code_sha256 = package(name)
            stub, stub_sha256 = package_source(stub_source(logical, template_text).encode("utf-8"))
            (out_dir / f"{api}.zip").write_bytes(data)
            (out_dir / f"{api}-stub.zip").write_bytes(stub)
            packages[api] = {"output": output, "zip": str(out_dir / f"{api}.zip"), "code_sha256": code_sha256,
                             "stub_zip": str(out_dir / f"{api}-stub.zip"), "stub_sha256": stub_sha256, "handler": name}  # fmt: skip
        print(json.dumps(packages, sort_keys=True))
        return 0
    if args.command in ("seed-items", "reset-requests", "seed-requests"):
        tables = {"bureau": args.bureau_table, "los": args.los_table}
        apps = set(args.app) if args.app else None
        if apps and apps - set(application_ids()):
            parser.error("--app must name an application of the sample")
        if args.command == "seed-items":
            print(json.dumps(seed_puts(tables, apps)))
        elif args.command == "seed-requests":
            print(json.dumps(seed_requests(tables, apps)))
        else:
            scans = {"bureau": read_json(args.bureau_scan), "los": read_json(args.los_scan)}
            print(json.dumps(reset_requests(tables, scans, apps)))
        return 0
    if args.command == "routes":
        for api, method, path, _ in ROUTES:
            print(f"{api} {method} {path.replace('{id}', APP)}")
        return 0
    if args.command == "application-ids":
        print("\n".join(application_ids()))
        return 0
    if args.command == "classify":
        kind, detail = classify(
            args.status,
            Path(args.headers).read_text(encoding="utf-8", errors="replace"),
            Path(args.body).read_text(encoding="utf-8", errors="replace"),
        )
        print(f"{kind}\t{detail}")
        return 0
    if args.command == "gate":
        if args.source_identity and not re.fullmatch(r"[\w+=,.@-]{2,64}", args.source_identity, flags=re.ASCII):
            parser.error("--source-identity: 2 to 64 letters, digits or +=,.@_-")
        try:
            gate = Gate(read_json(args.stack), args.region, source_identity=args.source_identity)
        except (ValueError, OSError) as error:
            print(f"the gate can't run: {error}", file=sys.stderr)
            return 2
        gate.run(gate_plan(args.phase, {"bureau": args.bureau_code, "los": args.los_code}, args.deployer_name))
        return 0
    if args.command == "call":
        for name in ("session_name", "source_identity"):
            value = getattr(args, name)
            if value and not re.fullmatch(r"[\w+=,.@-]{2,64}", value, flags=re.ASCII):
                parser.error(f"--{name.replace('_', '-')}: 2 to 64 letters, digits or +=,.@_-")
        try:
            body = Path(args.body).read_bytes() if args.body else None
            answer = call(read_json(args.stack), args.region, args.who, args.method, args.api, args.path, body,
                          "application/json" if body is not None else None, args.session_name, args.source_identity)  # fmt: skip
        except (ValueError, OSError, CredentialError) as error:
            print(f"the request wasn't sent: {error}", file=sys.stderr)
            return 2
        print(json.dumps(answer, sort_keys=True))
        return 0
    if args.command == "check-outputs":
        return report(check_outputs(read_json(args.stack), args.region), "every output is there, and they agree")
    if args.command == "check-methods":
        problems, count = check_methods(args.api, read_json(args.file))
        return report(problems, f"{count} methods, each AWS_IAM, no API key, a request validator")
    if args.command == "check-api":
        _, params = stack_view(read_json(args.stack))
        return report(check_api(read_json(args.file), params), "REGIONAL, with the stack's TLS policy and access mode")
    if args.command == "check-stage":
        return report(
            check_stage(read_json(args.file)),
            "throttled at 10 a second (burst 20), no execution logging, no access logs",
        )
    if args.command == "check-resource-policy":
        problems = check_resource_policy(args.api, read_json(args.file), read_json(args.stack), args.region)
        return report(
            problems, "the template's statements exactly, for the stack's principals; no Allow for every principal"
        )
    if args.command == "check-lambda-policy":
        stack = read_json(args.stack)
        outputs, params = stack_view(stack)
        partition, account = arn_parts(params.get("DeployerPrincipalArn", ""))
        api_id = outputs.get("BureauApiId" if args.api == "bureau" else "LosApiId", "")
        problems, count = check_lambda_policy(read_json(args.file), args.api, api_id, args.region, account, partition)
        return report(
            problems, f"{count} permissions, each for API Gateway with this API's SourceArn and SourceAccount"
        )
    if args.command == "tls-check":
        status, detail = tls11_check(args.host)
        print(f"{status}\t{detail}")
        return 0
    if args.command == "gateway-policy":
        try:
            print(json.dumps(gateway_policy_for(read_json(args.stack), args.part, args.region), indent=2))
        except ValueError as error:
            print(f"can't render the gateway's policy: {error}", file=sys.stderr)
            return 2
        return 0
    if args.command == "gateway-role-check":
        documents = [read_json(path) for path in args.documents]
        return 0 if carries_gateway_policy(documents, read_json(args.stack), args.region) else 1
    if args.command == "profile-bureau":
        try:
            return profile_bureau(args.mode, args.profile, args.host)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2
    return gateway_policies(args.mode, args.agentcore_json, args.gateway, args.entry)


if __name__ == "__main__":
    sys.exit(main())
