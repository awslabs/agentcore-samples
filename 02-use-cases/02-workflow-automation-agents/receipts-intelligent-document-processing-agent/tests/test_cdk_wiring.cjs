// Offline check of the CDK wiring: synthesizes the real stack from agentcore/agentcore.json
// with the pinned @aws/agentcore-cdk and asserts what lib/cdk-stack.ts adds to it.
// No AWS calls and no network. Run from the sample root after `npm run build` in agentcore/cdk:
//   node tests/test_cdk_wiring.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createRequire } = require('node:module');

const deny = () => {
  throw new Error('test_cdk_wiring: network access is not allowed');
};
for (const name of ['node:http', 'node:https']) Object.assign(require(name), { request: deny, get: deny });
require('node:net').connect = deny;
require('node:tls').connect = deny;
globalThis.fetch = deny;

const root = path.resolve(__dirname, '..');
const requireCdk = createRequire(path.join(root, 'agentcore/cdk/package.json'));
const { App } = requireCdk('aws-cdk-lib');
const { Template } = requireCdk('aws-cdk-lib/assertions');
const { transformAgentCoreJson } = requireCdk('@aws/agentcore-cdk');
const { AgentCoreStack } = requireCdk('./dist/lib/cdk-stack');

const spec = JSON.parse(fs.readFileSync(path.join(root, 'agentcore/agentcore.json'), 'utf8'));
const TARGET = { name: 'dev', account: '111122223333', region: 'us-west-2' };

function synth(target) {
  const app = new App();
  const stack = new AgentCoreStack(app, target ? 'AgentCore-ReceiptsAgent-dev' : 'AgentCore-ReceiptsAgent', {
    env: target ? { account: target.account, region: target.region } : undefined,
    application: transformAgentCoreJson(spec, { projectRoot: root, target }),
  });
  return Template.fromStack(stack).toJSON();
}

function check(template, label) {
  const resources = Object.entries(template.Resources);
  const ofType = type => resources.filter(([, r]) => r.Type === type).map(([id, r]) => [id, r.Properties]);
  const text = JSON.stringify(template);

  for (const [type, count] of Object.entries({
    'AWS::BedrockAgentCore::Runtime': 1,
    'AWS::BedrockAgentCore::Gateway': 1,
    'AWS::BedrockAgentCore::GatewayTarget': 5,
    'AWS::BedrockAgentCore::PolicyEngine': 1,
    'AWS::BedrockAgentCore::Policy': 2,
    'AWS::BedrockAgentCore::Evaluator': 1,
    'AWS::BedrockAgentCore::OnlineEvaluationConfig': 1,
    'AWS::DynamoDB::Table': 4,
    'AWS::S3::Bucket': 1,
    'AWS::SQS::Queue': 2,
    'AWS::Cognito::UserPool': 1,
  })) {
    assert.equal(ofType(type).length, count, `${label}: ${type}`);
  }
  assert.doesNotMatch(text, /PLACEHOLDER_/, `${label}: a PLACEHOLDER_ value reached the template`);

  // Gateway: Cognito JWT from this stack, Cedar in ENFORCE, targets on the stack's Lambdas.
  const [, gateway] = ofType('AWS::BedrockAgentCore::Gateway')[0];
  assert.equal(gateway.AuthorizerType, 'CUSTOM_JWT');
  const jwt = gateway.AuthorizerConfiguration.CustomJWTAuthorizer;
  assert.match(JSON.stringify(jwt.DiscoveryUrl), /InfraUserPool[0-9A-F]{8}"/);
  assert.match(JSON.stringify(jwt.DiscoveryUrl), /well-known\/openid-configuration/);
  assert.deepEqual(jwt.AllowedClients, [{ Ref: ofType('AWS::Cognito::UserPoolClient')[0][0] }]);
  assert.equal(gateway.PolicyEngineConfiguration.Mode, 'ENFORCE');
  const lambdaIds = new Set(ofType('AWS::Lambda::Function').map(([id]) => id));
  const targetNames = [];
  for (const [, target] of ofType('AWS::BedrockAgentCore::GatewayTarget')) {
    targetNames.push(target.Name);
    const arn = target.TargetConfiguration.Mcp.Lambda.LambdaArn;
    assert.ok(arn['Fn::GetAtt'] && lambdaIds.has(arn['Fn::GetAtt'][0]), `${label}: ${target.Name} Lambda`);
    assert.match(arn['Fn::GetAtt'][0], /^InfraTool/);
  }
  assert.deepEqual(
    targetNames.sort(),
    spec.agentCoreGateways[0].targets.map(t => t.name).sort()
  );

  // Cedar statements are the ones in agentcore.json.
  const statements = ofType('AWS::BedrockAgentCore::Policy').map(([, p]) => p.Definition.Policy.Statement);
  assert.deepEqual(statements.sort(), spec.policyEngines[0].policies.map(p => p.statement).sort());

  // Runtime: everything config.py reads from the stack.
  const [, runtime] = ofType('AWS::BedrockAgentCore::Runtime')[0];
  for (const name of [
    'AGENTCORE_GATEWAY_URL',
    'AGENTCORE_GATEWAY_TOKEN_ENDPOINT',
    'AGENTCORE_GATEWAY_CLIENT_ID',
    'AGENTCORE_GATEWAY_CLIENT_SECRET',
    'AGENTCORE_GATEWAY_OAUTH_SCOPES',
    'IDENTITY_KEY_ID',
    'APPCONFIG_APPLICATION',
    'APPCONFIG_ENVIRONMENT',
    'APPCONFIG_PROFILE',
    'DEFER_QUEUE_URL',
    'RUN_EVENT_BUS',
    'AGENT_MODEL_ID',
  ]) {
    assert.ok(runtime.EnvironmentVariables[name] !== undefined, `${label}: Runtime env ${name}`);
  }
  assert.equal(runtime.EnvironmentVariables.AGENTCORE_GATEWAY_OAUTH_SCOPES, 'agentcore/invoke');
  assert.match(JSON.stringify(runtime.EnvironmentVariables.AGENTCORE_GATEWAY_TOKEN_ENDPOINT), /oauth2\/token/);

  // Front door and drain call this Runtime, and only InvokeAgentRuntime.
  const runtimeId = ofType('AWS::BedrockAgentCore::Runtime')[0][0];
  for (const [prefix, envName] of [
    ['InfraTriggerFn', 'AGENTCORE_RUNTIME_ARN'],
    ['InfraDrainFn', 'RUNTIME_ARN'],
  ]) {
    const [id, fn] = ofType('AWS::Lambda::Function').find(([fid]) => fid.startsWith(prefix) && !fid.includes('Role'));
    assert.deepEqual(fn.Environment.Variables[envName], { 'Fn::GetAtt': [runtimeId, 'AgentRuntimeArn'] }, id);
    const roleId = fn.Role['Fn::GetAtt'][0];
    const invoke = ofType('AWS::IAM::Policy')
      .filter(([, p]) => p.Roles.some(r => r.Ref === roleId))
      .flatMap(([, p]) => p.PolicyDocument.Statement)
      .filter(s => JSON.stringify(s.Action).includes('bedrock-agentcore'));
    assert.equal(invoke.length, 1, id);
    assert.equal(invoke[0].Action, 'bedrock-agentcore:InvokeAgentRuntime', id);
  }

  // The Gateway role may invoke exactly the five tool Lambdas (and their versions).
  const gatewayRole = gateway.RoleArn['Fn::GetAtt'][0];
  const lambdaInvoke = ofType('AWS::IAM::Policy')
    .filter(([, p]) => p.Roles.some(r => r.Ref === gatewayRole))
    .flatMap(([, p]) => p.PolicyDocument.Statement)
    .filter(s => JSON.stringify(s.Action).includes('lambda:InvokeFunction'));
  const invoked = new Set(
    lambdaInvoke
      .flatMap(s => [s.Resource].flat())
      .map(r => JSON.stringify((r['Fn::GetAtt'] ?? r['Fn::Join'][1][0]['Fn::GetAtt'])[0]))
  );
  assert.deepEqual(
    [...invoked].sort(),
    ofType('AWS::BedrockAgentCore::GatewayTarget')
      .map(([, t]) => JSON.stringify(t.TargetConfiguration.Mcp.Lambda.LambdaArn['Fn::GetAtt'][0]))
      .sort()
  );

  // Outputs the scripts and live tests read by prefix.
  for (const key of ['RuntimeArn', 'StackNameOutput']) assert.ok(template.Outputs[key], `${label}: output ${key}`);
}

check(synth(TARGET), 'target dev');
check(synth(undefined), 'no target (agentcore build before the first deploy)');
console.log('test_cdk_wiring: OK');
