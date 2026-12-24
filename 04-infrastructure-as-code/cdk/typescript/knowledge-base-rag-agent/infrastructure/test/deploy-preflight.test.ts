/**
 * scripts/preflight.sh, the checks deploy.sh makes before it deploys: reading
 * infrastructure/.env, and stopping on an earlier version of the sample. The
 * aws CLI is a stand-in script, so nothing here calls AWS.
 */
import { spawnSync } from 'child_process';
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import * as path from 'path';

const PREFLIGHT = path.join(__dirname, '../../scripts/preflight.sh');

// One temp root for the run: the stand-in aws and the .env files
const root = mkdtempSync(path.join(tmpdir(), 'kb-rag-preflight-'));
afterAll(() => rmSync(root, { recursive: true, force: true }));

// Answers describe-stacks and describe-table from FAKE_STACKS and FAKE_TABLES
// (space separated); FAKE_ERROR makes every call fail with that message.
writeFileSync(
  path.join(root, 'aws'),
  `#!/bin/bash
[ -n "$FAKE_ERROR" ] && { echo "$FAKE_ERROR" >&2; exit 254; }
name=
while [ $# -gt 0 ]; do
  case "$1" in --stack-name|--table-name) name=$2; shift;; esac
  shift
done
for s in $FAKE_STACKS; do [ "$s" = "$name" ] && { echo UPDATE_COMPLETE; exit 0; }; done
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

describe('env_file_setting', () => {
  const read = (text: string, key = 'AWS_REGION') => {
    const file = path.join(root, `env-${Math.random().toString(36).slice(2)}`);
    writeFileSync(file, text);
    return run(`env_file_setting ${key}`, { ENV_FILE: file }).out;
  };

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

describe('check_earlier_version', () => {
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
