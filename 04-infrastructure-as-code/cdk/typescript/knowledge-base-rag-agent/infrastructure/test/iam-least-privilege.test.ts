/**
 * IAM least-privilege test
 *
 * Synthesizes every stack and fails on two kinds of over-broad grant:
 * - a bare "*" resource, unless every action is in the allowlist below;
 * - a resource that names a type but not the resource ("knowledge-base/*",
 *   "memory/*", "key/*", ...), which grants every resource of that type in
 *   the account instead of the one this template created.
 * Paths inside a named resource ("<bucket>/*", "<log group>:log-stream:*")
 * are fine: they stay within that resource.
 */

import { synthApp, SynthesizedApp } from './helpers/synth-app';

type Statement = {
  Effect: string;
  Action: string | string[];
  Resource?: unknown;
  NotResource?: unknown;
  Condition?: unknown;
};

/** Actions that AWS does not support resource-level permissions for */
const ALLOWED_WILDCARD_ACTIONS = new Set([
  // X-Ray trace and sampling APIs (added by the Runtime construct for tracing)
  'xray:PutTraceSegments',
  'xray:PutTelemetryRecords',
  'xray:GetSamplingRules',
  'xray:GetSamplingTargets',
  // CloudWatch metrics; the Runtime construct conditions it on its namespace
  'cloudwatch:PutMetricData',
]);

/** Listing log groups takes "log-group:*"; it reads names, nothing in them */
const LIST_ALL_LOG_GROUPS = new Set(['logs:DescribeLogGroups']);

/** Resource types this template creates; a grant must name the instance */
const ANY_INSTANCE_OF_TYPE =
  /:(knowledge-base|memory|runtime|collection|key|table|inference-profile|foundation-model|agent|agent-alias|secret|function|topic|bucket|workload-identity|log-group)[/:]\*(\/.*)?$/;

/** Every workload identity in the directory, rather than this agent's own */
const EVERY_WORKLOAD_IDENTITY = /\/workload-identity\/\*$/;

/** A log group path every runtime shares, rather than this runtime's own */
const EVERY_RUNTIME_LOG_GROUP = /log-group:\/aws\/bedrock-agentcore\/runtimes\/\*/;

/**
 * A cross-Region inference profile can route to its model in any of its
 * Regions, so the foundation-model ARN needs a "*" Region. Allowed only when
 * the model ID itself is specific.
 */
const ANY_REGION_ONE_MODEL = /^arn:aws:bedrock:\*::foundation-model\/[^*]+$/;

const resourceText = (r: unknown): string =>
  typeof r === 'string'
    ? r
    : JSON.stringify(r)
        .replace(/\{"Ref":"AWS::Partition"\}/g, 'aws')
        .replace(/[{}[\]"]|Fn::Join|,/g, '');

const tooBroad = (actions: string[], r: unknown): boolean => {
  if (r === '*') return !actions.every(a => ALLOWED_WILDCARD_ACTIONS.has(a));
  const text = resourceText(r);
  if (ANY_REGION_ONE_MODEL.test(text)) return false;
  if (/log-group:\*$/.test(text) && actions.every(a => LIST_ALL_LOG_GROUPS.has(a))) return false;
  return (
    ANY_INSTANCE_OF_TYPE.test(text) ||
    EVERY_WORKLOAD_IDENTITY.test(text) ||
    EVERY_RUNTIME_LOG_GROUP.test(text) ||
    /:bedrock:\*:/.test(text)
  );
};

describe('IAM least privilege', () => {
  let app: SynthesizedApp;
  const found: { where: string; actions: string[]; resource: unknown; confined: boolean }[] = [];
  const denies: { where: string; st: Statement }[] = [];
  const managed: string[] = [];

  beforeAll(() => {
    app = synthApp();
    for (const [stack, t] of Object.entries(app.templates)) {
      for (const [id, r] of Object.entries<any>(t.Resources ?? {})) {
        const docs: { Statement: Statement[] }[] = [];
        if (r.Type === 'AWS::IAM::Policy' || r.Type === 'AWS::IAM::ManagedPolicy') {
          docs.push(r.Properties.PolicyDocument);
        }
        if (r.Type === 'AWS::IAM::Role') {
          for (const p of r.Properties.Policies ?? []) docs.push(p.PolicyDocument);
        }
        for (const d of docs) {
          const list = (v: unknown) => (Array.isArray(v) ? v : [v]);
          // Actions this policy denies outside a set of specific resources
          const confined = new Set(
            d.Statement.filter(
              s =>
                s.Effect === 'Deny' &&
                s.NotResource !== undefined &&
                list(s.NotResource).every(r => !tooBroad(['x'], r))
            ).flatMap(s => list(s.Action) as string[])
          );
          for (const s of d.Statement.filter(st => st.Effect === 'Allow')) {
            const actions = list(s.Action) as string[];
            for (const res of list(s.Resource)) {
              found.push({
                where: `${stack}/${id}`,
                actions,
                resource: res,
                confined: actions.every(a => confined.has(a)),
              });
            }
          }
          denies.push(
            ...d.Statement.filter(st => st.Effect === 'Deny').map(st => ({
              where: `${stack}/${id}`,
              st,
            }))
          );
        }
        for (const arn of r.Type === 'AWS::IAM::Role'
          ? (r.Properties.ManagedPolicyArns ?? [])
          : []) {
          managed.push(
            JSON.stringify(arn)
              .replace(/.*:iam::aws:policy\//, '')
              .replace(/["\]}]+$/, '')
          );
        }
      }
    }
  }, 180000);

  afterAll(() => app?.cleanup());

  it('grants no wildcard resources outside the allowlist', () => {
    const violations = found
      .filter(f => !f.confined && tooBroad(f.actions, f.resource))
      .map(f => `${f.where}: ${f.actions.join(',')} on ${JSON.stringify(f.resource)}`);
    expect(violations).toEqual([]);
    // Positive control: the scan saw the template's grants
    expect(found.length).toBeGreaterThan(20);
  });

  it('flags the broad grants this template used to have', () => {
    // Mutation check on the rule itself, using the old grants verbatim
    expect(
      tooBroad(['bedrock:Retrieve'], 'arn:aws:bedrock:us-east-1:111111111111:knowledge-base/*')
    ).toBe(true);
    expect(tooBroad(['bedrock:InvokeModel'], 'arn:aws:bedrock:*::foundation-model/*')).toBe(true);
    expect(
      tooBroad(
        ['bedrock-agentcore:ListEvents'],
        'arn:aws:bedrock-agentcore:us-east-1:111111111111:memory/*'
      )
    ).toBe(true);
    expect(tooBroad(['kms:Decrypt'], '*')).toBe(true);
    expect(
      tooBroad(['aoss:APIAccessAll'], 'arn:aws:aoss:us-east-1:111111111111:collection/*')
    ).toBe(true);
    // ... and allows what is scoped
    expect(
      tooBroad(['s3:GetObject'], { 'Fn::Join': ['', [{ 'Fn::GetAtt': ['Bucket', 'Arn'] }, '/*']] })
    ).toBe(false);
    expect(
      tooBroad(
        ['bedrock:InvokeModel'],
        'arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5'
      )
    ).toBe(false);
    expect(tooBroad(['xray:PutTraceSegments'], '*')).toBe(false);
  });

  it('flags grants on every workload identity or every runtime log group', () => {
    const arn =
      'arn:aws:bedrock-agentcore:us-east-1:111111111111:workload-identity-directory/default';
    expect(
      tooBroad(['bedrock-agentcore:GetWorkloadAccessToken'], `${arn}/workload-identity/*`)
    ).toBe(true);
    expect(
      tooBroad(
        ['logs:PutLogEvents'],
        'arn:aws:logs:us-east-1:111111111111:log-group:/aws/bedrock-agentcore/runtimes/*'
      )
    ).toBe(true);
    expect(tooBroad(['logs:PutLogEvents'], 'arn:aws:logs:us-east-1:111111111111:log-group:*')).toBe(
      true
    );
    expect(
      tooBroad(['logs:DescribeLogGroups'], 'arn:aws:logs:us-east-1:111111111111:log-group:*')
    ).toBe(false);
  });

  it('confines the runtime role to its own workload identity and log groups', () => {
    const runtimeDenies = denies.filter(d =>
      d.where.startsWith('AgentCoreRuntimeStack/AgentRuntime')
    );
    const text = JSON.stringify(runtimeDenies.map(d => d.st));
    expect(text).toContain('workload-identity/knowledge_base_rag_agent-*');
    expect(text).toContain('log-group:/aws/bedrock-agentcore/runtimes/knowledge_base_rag_agent-*');
    // The construct's broad allows are there, and only the denies make them pass
    const confinedAllows = found.filter(
      f => f.where.startsWith('AgentCoreRuntimeStack/AgentRuntime') && f.confined
    );
    expect(confinedAllows.length).toBeGreaterThanOrEqual(2);
  });

  it('attaches only the AWS managed policies the docs name', () => {
    expect([...new Set(managed)].sort()).toEqual(
      [
        'service-role/AWSLambdaBasicExecutionRole',
        'service-role/AmazonAPIGatewayPushToCloudWatchLogs',
      ].sort()
    );
  });

  it('lets the runtime invoke only the configured model', () => {
    const invoke = found.filter(
      f => f.where.startsWith('AgentCoreRuntimeStack/') && f.actions.includes('bedrock:InvokeModel')
    );
    expect(invoke.map(f => JSON.stringify(f.resource)).sort()).toEqual(
      [
        '"arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5"',
        '"arn:aws:bedrock:us-east-1:111111111111:inference-profile/us.anthropic.claude-sonnet-5-5"',
      ].sort()
    );
  });
});
