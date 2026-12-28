/**
 * scripts/preflight.sh, the checks the sample's scripts make before they call
 * AWS: reading infrastructure/.env, picking the Region, and stopping on an
 * earlier version of the sample. The aws CLI is a stand-in script, so nothing
 * here calls AWS.
 */
import { spawnSync } from 'child_process';
import * as dotenv from 'dotenv';
import { SESSIONS_TABLE_NAME } from '../lib/stacks/database-stack';
import {
  DEFAULT_MODEL_ID,
  INFERENCE_PROFILE_PREFIXES,
} from '../lib/stacks/agentcore-runtime-stack';
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import * as path from 'path';

const PREFLIGHT = path.join(__dirname, '../../scripts/preflight.sh');

// One temp root for the run: the stand-in aws and the .env files
const root = mkdtempSync(path.join(tmpdir(), 'kb-rag-preflight-'));
afterAll(() => rmSync(root, { recursive: true, force: true }));

// Answers describe-stacks and describe-table from FAKE_STACKS and FAKE_TABLES
// (space separated); FAKE_ERROR makes every call fail with that message.
// FAKE_PROFILE_REGION answers "aws configure get region"; FAKE_OUTPUT answers
// an Outputs query on a stack in FAKE_STACKS.
writeFileSync(
  path.join(root, 'aws'),
  `#!/bin/bash
[ -n "$FAKE_ERROR" ] && { echo "$FAKE_ERROR" >&2; exit 254; }
if [ "$1" = bedrock ]; then
  id=$4
  for m in $FAKE_MODELS; do
    if [ "$m" = "$id" ]; then
      [ "$2" = get-foundation-model ] && echo "\${FAKE_INFERENCE_TYPES:-ON_DEMAND}" || echo ACTIVE
      exit 0
    fi
  done
  echo "An error occurred (ResourceNotFoundException) when calling the $2 operation: not found" >&2
  exit 254
fi
if [ "$1 $2 $3" = "configure get region" ]; then
  [ -n "$FAKE_PROFILE_REGION" ] && { echo "$FAKE_PROFILE_REGION"; exit 0; }
  exit 1
fi
name=; query=
while [ $# -gt 0 ]; do
  case "$1" in --stack-name|--table-name) name=$2; shift;; --query) query=$2; shift;; esac
  shift
done
for s in $FAKE_STACKS; do
  if [ "$s" = "$name" ]; then
    case "$query" in *Outputs*) echo "\${FAKE_OUTPUT:-None}";; *) echo UPDATE_COMPLETE;; esac
    exit 0
  fi
done
for t in $FAKE_TABLES; do [ "$t" = "$name" ] && { echo ACTIVE; exit 0; }; done
if [[ " $FAKE_TABLE_NAMES " == *" $name "* ]]; then
  echo "An error occurred (ResourceNotFoundException) when calling the DescribeTable operation: Requested resource not found" >&2
else
  echo "An error occurred (ValidationError) when calling the DescribeStacks operation: Stack with id $name does not exist" >&2
fi
exit 254
`
);
chmodSync(path.join(root, 'aws'), 0o755);

function run(script: string, env: Record<string, string> = {}) {
  const r = spawnSync('bash', ['-c', `. "${PREFLIGHT}"; ${script}`], {
    env: {
      PATH: `${root}:${process.env.PATH}`,
      AWS_DEPLOY_REGION: 'us-west-2',
      FAKE_TABLE_NAMES: 'AgentCore-Sessions',
      ...env,
    },
    encoding: 'utf-8',
  });
  return { status: r.status, out: r.stdout, err: r.stderr };
}

let envFiles = 0;
function envFile(text: string): string {
  const file = path.join(root, `env-${envFiles++}`);
  writeFileSync(file, text);
  return file;
}

describe('env_file_setting', () => {
  const read = (text: string, key = 'AWS_REGION') =>
    run(`env_file_setting ${key}`, { ENV_FILE: envFile(text) }).out;

  // bin/app.ts reads the same file with dotenv: both must agree
  it.each([
    'AWS_REGION=eu-west-1\n',
    'AWS_REGION="eu-west-1"\n',
    "AWS_REGION='eu-west-1'\n",
    'AWS_REGION=`eu-west-1`\n',
    'AWS_REGION=eu-west-1 # Ireland\n',
    'AWS_REGION=eu-west-1#Ireland\n',
    'AWS_REGION="eu-west-1#x"\n',
    'AWS_REGION = eu-west-1   \n',
    'export AWS_REGION=eu-west-1\n',
    'AWS_REGION: eu-west-1\n',
    'AWS_REGION=eu-west-1\r\n',
    '\ufeffAWS_REGION=eu-west-1\n',
    'AWS_REGION=us-east-1\nAWS_REGION=eu-west-1',
    '# AWS_REGION=eu-west-1\n',
    'AWS_REGION=\n',
    'AWS_REGION=#nothing\n',
    'MY_AWS_REGION=eu-west-1\nAWS_REGION_X=x\n',
  ])('reads %j as dotenv does', text => {
    expect(read(text)).toBe(dotenv.parse(text).AWS_REGION ?? '');
  });

  it.each([
    ['AWS_REGION=eu-west-1\n', 'eu-west-1'],
    ['AWS_REGION="eu-west-1"\n', 'eu-west-1'],
    ["AWS_REGION='eu-west-1'\n", 'eu-west-1'],
    ['AWS_REGION=eu-west-1 # Ireland\n', 'eu-west-1'],
    ['AWS_REGION = eu-west-1   \n', 'eu-west-1'],
    ['export AWS_REGION=eu-west-1\n', 'eu-west-1'],
    ['AWS_REGION=eu-west-1\r\n', 'eu-west-1'],
    ['AWS_REGION=us-east-1\nAWS_REGION=eu-west-1', 'eu-west-1'],
    ['# AWS_REGION=eu-west-1\n', ''],
    ['AWS_REGION=\n', ''],
    ['AWS_REGION=#nothing\n', ''],
    ['MY_AWS_REGION=eu-west-1\nAWS_REGION_X=x\n', ''],
  ])('reads %j as %j', (text, expected) => {
    expect(read(text)).toBe(expected);
  });

  it('reads the other keys deploy.sh needs', () => {
    expect(read('ENABLE_TRACING=false\n', 'ENABLE_TRACING')).toBe('false');
  });

  it('prints nothing when there is no file', () => {
    expect(run('env_file_setting AWS_REGION', { ENV_FILE: path.join(root, 'missing') }).out).toBe(
      ''
    );
  });
});

describe('resolve_region', () => {
  const region = (env: Record<string, string>, text = '') =>
    run('resolve_region', { ENV_FILE: envFile(text), ...env }).out;

  it('takes AWS_REGION from the shell over the file', () => {
    expect(region({ AWS_REGION: 'us-west-2' }, 'AWS_REGION=eu-west-1\n')).toBe('us-west-2');
  });

  it("takes the file's AWS_REGION over the shell's AWS_DEFAULT_REGION, as CDK does", () => {
    expect(region({ AWS_DEFAULT_REGION: 'us-west-2' }, 'AWS_REGION=eu-west-1\n')).toBe('eu-west-1');
  });

  it("keeps the shell's empty AWS_REGION, as dotenv does, and moves on", () => {
    expect(
      region({ AWS_REGION: '', AWS_DEFAULT_REGION: 'us-west-2' }, 'AWS_REGION=eu-west-1\n')
    ).toBe('us-west-2');
  });

  it('falls back to AWS_DEFAULT_REGION, then the CLI profile', () => {
    expect(region({}, 'AWS_DEFAULT_REGION=eu-west-1\n')).toBe('eu-west-1');
    expect(region({ FAKE_PROFILE_REGION: 'ap-south-1' })).toBe('ap-south-1');
  });

  it('prints nothing when no Region is set anywhere', () => {
    expect(region({})).toBe('');
  });
});

describe('require_region', () => {
  const req = (env: Record<string, string>) =>
    run('require_region && echo "$AWS_REGION $AWS_DEFAULT_REGION $AWS_DEPLOY_REGION"', {
      ENV_FILE: path.join(root, 'missing'),
      ...env,
    });

  it('exports one Region for every later call', () => {
    const r = req({ AWS_DEFAULT_REGION: 'eu-west-1' });
    expect(r.status).toBe(0);
    expect(r.out.trim()).toBe('eu-west-1 eu-west-1 eu-west-1');
  });

  it.each([[{}], [{ AWS_REGION: 'eu-west-1; rm -rf ~' }], [{ AWS_REGION: 'europe' }]])(
    'stops on a missing or malformed Region (%j)',
    env => {
      expect(req(env as Record<string, string>).status).toBe(1);
    }
  );
});

describe('stack_output', () => {
  it('prints the value', () => {
    const r = run('stack_output S Key', { FAKE_STACKS: 'S', FAKE_OUTPUT: 'bucket-1' });
    expect([r.status, r.out]).toEqual([0, 'bucket-1']);
  });

  it('stops, saying which Region it looked in, when the stack or output is missing', () => {
    const missing = run('stack_output S Key');
    expect(missing.status).toBe(1);
    expect(missing.err).toContain('us-west-2');
    expect(run('stack_output S Key', { FAKE_STACKS: 'S' }).status).toBe(1);
  });
});

describe('check_earlier_version', () => {
  it('looks for the table name the database stack creates', () => {
    expect(run('printf %s "$SESSIONS_TABLE"').out).toBe(SESSIONS_TABLE_NAME);
  });

  it('checks the model bin/app.ts uses by default', () => {
    expect(run('printf %s "$DEFAULT_MODEL_ID"').out).toBe(DEFAULT_MODEL_ID);
  });

  it('treats as profiles the prefixes the runtime stack grants as profiles', () => {
    expect(run('printf %s "$INFERENCE_PROFILE_PREFIXES"').out.split(' ')).toEqual(
      INFERENCE_PROFILE_PREFIXES
    );
  });

  it('passes a clean account', () => {
    expect(run('check_earlier_version').status).toBe(0);
  });

  it('passes a redeploy of this version', () => {
    const r = run('check_earlier_version', {
      FAKE_STACKS: 'AgentCoreDatabaseStack',
      FAKE_TABLES: 'AgentCore-Sessions',
    });
    expect(r.status).toBe(0);
  });

  it('stops on the earlier OpenSearch version', () => {
    const r = run('check_earlier_version', { FAKE_STACKS: 'AgentCoreOpenSearchStack' });
    expect(r.status).toBe(1);
    expect(r.err).toContain('AgentCoreOpenSearchStack');
  });

  it('stops on a retained sessions table no stack owns', () => {
    const r = run('check_earlier_version', { FAKE_TABLES: 'AgentCore-Sessions' });
    expect(r.status).toBe(1);
    expect(r.err).toContain('delete-table --table-name AgentCore-Sessions');
  });

  it('warns about the unused network stack and carries on', () => {
    const r = run('check_earlier_version', { FAKE_STACKS: 'AgentCoreNetworkStack' });
    expect(r.status).toBe(0);
    expect(r.err).toContain('delete-stack --stack-name AgentCoreNetworkStack');
  });

  it("stops when it can't ask, rather than reading an error as 'not there'", () => {
    const r = run('check_earlier_version', {
      FAKE_ERROR: 'An error occurred (ExpiredToken) when calling the DescribeStacks operation',
    });
    expect(r.status).toBe(1);
    expect(r.err).toContain('ExpiredToken');
  });
});

describe('check_model', () => {
  const check = (env: Record<string, string>, text = '') =>
    run('check_model', { ENV_FILE: envFile(text), ...env });

  it('passes a model Bedrock offers in the Region', () => {
    expect(check({ FAKE_MODELS: DEFAULT_MODEL_ID }).status).toBe(0);
    expect(
      check({ FAKE_MODELS: 'eu.anthropic.m' }, 'AGENTCORE_MODEL_ID=eu.anthropic.m\n').status
    ).toBe(0);
  });

  it("stops on a model the Region doesn't offer, naming it", () => {
    const r = check({ FAKE_MODELS: 'other' });
    expect(r.status).toBe(1);
    expect(r.err).toContain(DEFAULT_MODEL_ID);
  });

  it("stops when it can't ask", () => {
    const r = check({ FAKE_ERROR: 'An error occurred (ExpiredToken)' });
    expect(r.status).toBe(1);
    expect(r.err).toContain('ExpiredToken');
  });

  it("stops on a model that can't be invoked on demand, naming a profile to use", () => {
    const r = check(
      { FAKE_MODELS: 'anthropic.m-v1:0', FAKE_INFERENCE_TYPES: 'INFERENCE_PROFILE' },
      'AGENTCORE_MODEL_ID=anthropic.m-v1:0\n'
    );
    expect(r.status).toBe(1);
    expect(r.err).toContain('us.anthropic.m-v1:0');
    expect(
      check({ FAKE_MODELS: 'anthropic.m-v1:0' }, 'AGENTCORE_MODEL_ID=anthropic.m-v1:0\n').status
    ).toBe(0);
  });

  it('checks an ID with an unknown prefix as a model, not a profile', () => {
    expect(check({ FAKE_MODELS: 'xx.model.v1' }, 'AGENTCORE_MODEL_ID=xx.model.v1\n').status).toBe(
      0
    );
    expect(check({ FAKE_MODELS: 'other' }, 'AGENTCORE_MODEL_ID=xx.model.v1\n').status).toBe(1);
  });
});
