# Entitlement-based discovery in AWS Agent Registry

Entitlement-based discovery lets teams share one registry while each caller sees a catalog tailored to their role or business needs. Registry first authorizes the discovery request through IAM or a JWT authorizer. It then evaluates the record visibility configuration against caller attributes, such as IAM role tags or JWT claims, and metadata on approved records. This keeps search results relevant and lets publishers manage separate audiences in a shared catalog. Access to invoke a discovered tool is controlled by the tool's own authorization.

![Registry authorizes discovery, checks caller attributes against record metadata, and returns matching approved records.](images/discovery-flow.png)

Use [`ebd_sample.py`](ebd_sample.py) to create a registry, publish sample MCP records, and verify what each caller can discover. Run either walkthrough independently.

- [IAM role tags](#iam-role-tags) shows what production, development, and untagged roles can discover and how approval changes the production catalog.
- [JWT claims](#jwt-claims) shows how business access, compliance, and sensitivity claims shape each caller's catalog.

## Prerequisites

Use Python 3.11 or later, the current AWS SDK for Python (Boto3), and an AWS account and Region with entitlement-based discovery. Set `AWS_REGION` and replace `publisher` in the commands with your publishing AWS CLI profile. This profile needs Registry and record management permissions, including `agent-registry:PutRecordVisibilityConfiguration`, and permission to approve records. If a separate profile handles approvals, add `--curator-profile CURATOR_PROFILE` to `setup` and `promote`.

```bash
export AWS_REGION=us-east-1
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade -r requirements.txt
```

## IAM role tags

**1. Create the registry and publish records.**

```bash
python ebd_sample.py --state iam-state.json setup --scenario iam \
  --name PlatformTools --owner-profile publisher
```

**2. Set up discovery-only roles.** The sample can create three roles tagged `environment=prod`, `environment=dev`, or untagged. Set `TRUSTED_IAM_ARN` to the ARN of the specific IAM role or user that will assume them. An account root ARN delegates trust to the account, where administrators can authorize other principals to assume the roles. The trusted principal needs `sts:AssumeRole` on the three roles, and the publisher needs permission to create and manage them.

```bash
python ebd_sample.py --state iam-state.json create-roles --owner-profile publisher \
  --prefix YOUR_UNIQUE_PREFIX --trusted-arn "$TRUSTED_IAM_ARN"
```

Use the same prefix and trusted ARN if you retry `create-roles`. The publisher needs `iam:GetRole` to check any roles created by the earlier attempt.

Set `PROD_ROLE_ARN` to the production role ARN printed by `create-roles` and `SOURCE_PROFILE` to the profile for the trusted principal. Configure the production profile, then repeat with the corresponding ARNs for `ebd-dev` and `ebd-untagged`.

```bash
aws configure set role_arn "$PROD_ROLE_ARN" --profile ebd-prod
aws configure set source_profile "$SOURCE_PROFILE" --profile ebd-prod
```

Each sample role gets the same permissions policy. `create-roles` substitutes the registry ARN and adds every sample record ARN to the second statement. `GetDiscoverableRegistryRecord` is the IAM permission checked for each record requested through BatchGet. You can use this policy with your own discovery roles by substituting your resource ARNs.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "agent-registry:ListDiscoverableRegistryRecords",
        "agent-registry:SearchDiscoverableRegistryRecords"
      ],
      "Resource": "<registry-arn>"
    },
    {
      "Effect": "Allow",
      "Action": "agent-registry:GetDiscoverableRegistryRecord",
      "Resource": [
        "<registry-arn>/record/<record-id>"
      ]
    }
  ]
}
```

**3. Verify discovery.**

```bash
python ebd_sample.py --state iam-state.json verify --caller prod --profile ebd-prod
python ebd_sample.py --state iam-state.json verify --caller dev --profile ebd-dev
python ebd_sample.py --state iam-state.json verify --caller untagged --profile ebd-untagged
```

Production sees payments and search. Development also sees the preview code assistant. The untagged role sees an empty catalog. The visibility configuration hides the data export record while its metadata marks it as under review.

**4. Promote the preview record and verify again.** The command updates the code assistant's metadata and approves a new revision. Production can now discover it.

```bash
python ebd_sample.py --state iam-state.json promote --owner-profile publisher
python ebd_sample.py --state iam-state.json verify --caller prod --profile ebd-prod
```

**5. Clean up.** This deletes the sample records, registry, and any roles created with `create-roles`. After cleanup succeeds, the command removes `iam-state.json` so you can run the walkthrough again.

```bash
python ebd_sample.py --state iam-state.json cleanup --owner-profile publisher
```

## JWT claims

**1. Create the issuer and registry.** The command creates a Cognito Essentials user pool, four confidential app clients, and a Lambda trigger that adds claims to access tokens. It also creates the registry and publishes the sample records. The publisher profile needs permission to manage those Cognito and Lambda resources, the Lambda execution role and its log group, and to pass the role to Lambda. Cognito machine-to-machine pricing applies.

```bash
python ebd_sample.py --state jwt-state.json setup --scenario jwt \
  --name BusinessTools --owner-profile publisher
```

The trigger issues these claims based on which app client requests a token.

| Caller | `data_access` | `compliance` | `sensitivity` |
| --- | --- | --- | --- |
| `finance` | `["financial", "engineering"]` | `["SOX"]` | `high` |
| `engineering` | `["engineering"]` | `["none"]` | `medium` |
| `hr-case` | `["PII"]` | `["HIPAA"]` | `medium` |
| `hr-audit` | `["PII"]` | `["SOX", "HIPAA"]` | `medium` |

Engineering uses `"none"` so the caller's compliance reference resolves. It can discover eligible engineering records with no compliance label.

**2. Compare the HR catalogs.** `verify` uses `--profile` to retrieve the sample app client secret with `cognito-idp:DescribeUserPoolClient` and request a short-lived token. It uses that token to call Registry discovery.

```bash
python ebd_sample.py --state jwt-state.json verify --caller hr-case --profile publisher
python ebd_sample.py --state jwt-state.json verify --caller hr-audit --profile publisher
```

Both HR callers discover benefits enrollment and IT helpdesk. HR audit also discovers benefits and payroll sync. Payroll processing remains hidden from both callers because it requires high sensitivity. You can also use `--caller finance` and `--caller engineering`.

**3. Clean up.** This deletes the registry and sample Cognito resources, including the Lambda trigger, its execution role, and its log group. It removes `jwt-state.json` once cleanup succeeds.

```bash
python ebd_sample.py --state jwt-state.json cleanup --owner-profile publisher
```

To use your own issuer, pass its OpenID configuration URL via `--discovery-url` and repeat `--allowed-client` for each trusted app client ID during setup. Issue access tokens with the claims above and pass them to `verify` in the `EBD_ACCESS_TOKEN` environment variable.

## Command reference

Put `--state`, `--region`, and `--timeout` before the command. Use the same state file and Region for all steps in a run.

| Option | What it controls |
| --- | --- |
| `--state` | JSON file with resource IDs for verification and cleanup. `setup` requires a new file in an existing writable directory. If a run stops partway through, use `cleanup` with that file before retrying. |
| `--region` | AWS Region. Defaults to `AWS_REGION`, then `us-east-1`. |
| `--timeout` | Seconds to wait for each asynchronous AWS step. Defaults to 600. |
| `--scenario`, `--name` | Discovery authorization mode (`iam` or `jwt`) and the new registry name. |
| `--owner-profile`, `--curator-profile` | AWS CLI profiles for resource management and record approval. The curator defaults to the owner. |
| `--prefix`, `--trusted-arn` | Unique prefix for the three IAM discovery role names and the IAM role or user ARN trusted to assume them. |
| `--caller`, `--profile` | Catalog to verify and the AWS CLI profile used for IAM discovery or to request a sample Cognito token. |
| `--query`, `--token-env` | Optional semantic search query and environment variable holding an existing JWT access token. |

Run `python ebd_sample.py <command> --help` for command-specific options.

`setup` attaches the record visibility configuration with `UpdateRegistry` and revision `NO_CONFIG`. `verify` checks all List and BatchGet results, confirms hidden IDs return `RESOURCE_NOT_FOUND`, and checks that semantic search returns eligible records.
