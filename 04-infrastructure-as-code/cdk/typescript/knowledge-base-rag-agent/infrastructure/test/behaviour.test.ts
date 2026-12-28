/**
 * What the deployed sample does, as opposed to how it is secured: which API
 * routes exist, CORS, the runtime endpoint, monitoring and the Region.
 */

import { mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import * as path from 'path';
import { synthApp, SynthesizedApp } from './helpers/synth-app';
import { API_NAME, API_STAGE, CHAT_FUNCTION_TIMEOUT } from '../lib/stacks/api-stack';

type R = { where: string; type: string; props: any };

function resources(app: SynthesizedApp): R[] {
  return Object.entries(app.templates).flatMap(([stack, t]) =>
    Object.entries<any>(t.Resources ?? {}).map(([id, r]) => ({
      where: `${stack}/${id}`,
      type: r.Type,
      props: r.Properties ?? {},
    }))
  );
}

describe('default deployment', () => {
  let app: SynthesizedApp;
  let all: R[];
  const ofType = (type: string) => all.filter(r => r.type === type);

  beforeAll(() => {
    app = synthApp();
    all = resources(app);
  }, 180000);
  afterAll(() => app?.cleanup());

  it('serves the chat route and the health checks, and nothing else', () => {
    const paths = ofType('AWS::ApiGateway::Resource')
      .map(r => r.props.PathPart)
      .sort();
    expect(paths).toEqual(['api', 'auth-health', 'chat', 'health', 'invoke']);
    const methods = ofType('AWS::ApiGateway::Method').map(m => m.props.HttpMethod);
    expect(methods).not.toContain('OPTIONS');
  });

  it('adds no CORS: the console and the API share one origin', () => {
    const [chat] = ofType('AWS::Lambda::Function').filter(
      f => f.props.FunctionName === 'AgentCoreApi-Chat'
    );
    expect(chat.props.Environment.Variables.ALLOWED_ORIGINS).toBe('');
  });

  it('deploys nothing the sample does not use: no VPC, identity pool or data bucket', () => {
    expect(all.filter(r => r.type.startsWith('AWS::EC2::'))).toEqual([]);
    expect(all.filter(r => r.type.startsWith('AWS::Cognito::IdentityPool'))).toEqual([]);
    // Storage holds the key and the access logs bucket only; documents are in
    // the knowledge base stack's bucket
    const storageBuckets = ofType('AWS::S3::Bucket').filter(b =>
      b.where.startsWith('AgentCoreStorageStack/')
    );
    expect(storageBuckets).toHaveLength(1);
  });

  it('keeps one table, of session owners, with no index', () => {
    const tables = ofType('AWS::DynamoDB::Table');
    expect(tables).toHaveLength(1);
    expect(tables[0].props.TableName).toBe('AgentCore-Sessions');
    expect(tables[0].props.GlobalSecondaryIndexes).toBeUndefined();
    const chatGrants = ofType('AWS::IAM::Policy')
      .filter(r => r.where.startsWith('AgentCoreApiStack/'))
      .flatMap(r => r.props.PolicyDocument.Statement as any[])
      .filter(st => [st.Action].flat().some((a: string) => a.startsWith('dynamodb:')));
    expect(JSON.stringify(chatGrants)).not.toContain('/index/');
  });

  it('writes only the SSM parameters some stack or script reads', () => {
    const names = ofType('AWS::SSM::Parameter').map(p =>
      JSON.stringify(p.props.Name)
        .replace(/.*\/AgentCoreTemplate\//, '')
        .replace(/"$/, '')
    );
    expect(names.sort()).toEqual(
      [
        'AccessLogsBucketName',
        'AgentCore/MemoryArn',
        'AgentCore/MemoryId',
        'AgentCore/RuntimeArn',
        'ApiEndpoint',
        'ChatFunctionName',
        'CommonLayerArn',
        'DataSourceId',
        'EncryptionKeyArn',
        'KnowledgeBaseArn',
        'KnowledgeBaseBucket',
        'KnowledgeBaseId',
        'Tables/sessionsTableName',
      ].sort()
    );
  });

  it('validates the chat body in API Gateway against the schema the Lambda expects', () => {
    const [validator] = ofType('AWS::ApiGateway::RequestValidator');
    expect(validator.props.ValidateRequestBody).toBe(true);
    const [model] = ofType('AWS::ApiGateway::Model').filter(m => m.props.Name === 'ChatRequest');
    const schema = model.props.Schema;
    expect(schema.required).toEqual(['message']);
    expect(schema.additionalProperties).toBe(false);
    expect(schema.properties.message).toMatchObject({ minLength: 1, maxLength: 4000 });
    expect(schema.properties.sessionId).toMatchObject({ minLength: 33, maxLength: 256 });
  });

  it('applies the chat schema whatever the request Content-Type', () => {
    const [model] = ofType('AWS::ApiGateway::Model').filter(m => m.props.Name === 'ChatRequest');
    const posts = ofType('AWS::ApiGateway::Method').filter(m => m.props.HttpMethod === 'POST');
    expect(posts).toHaveLength(1);
    const models = posts[0].props.RequestModels;
    expect(Object.keys(models).sort()).toEqual(['$default', 'application/json']);
    for (const ref of Object.values(models)) {
      expect(ref).toEqual({ Ref: model.where.split('/')[1] });
    }
    expect(posts[0].props.RequestValidatorId).toBeDefined();
  });

  it('requires a Cognito ID token on every route but the public health check', () => {
    const paths = new Map(
      ofType('AWS::ApiGateway::Resource').map(r => [r.where.split('/')[1], r.props.PathPart])
    );
    const methods = ofType('AWS::ApiGateway::Method').map(m => ({
      path: paths.get(m.props.ResourceId?.Ref),
      method: m.props.HttpMethod,
      auth: m.props.AuthorizationType,
    }));
    expect(methods.length).toBeGreaterThanOrEqual(3);
    for (const m of methods) {
      const expected = m.path === 'health' && m.method === 'GET' ? 'NONE' : 'COGNITO_USER_POOLS';
      expect([m.path, m.method, m.auth]).toEqual([m.path, m.method, expected]);
    }
  });

  it("lets only the sample's Cognito app client call the runtime", () => {
    const [runtime] = ofType('AWS::BedrockAgentCore::Runtime');
    const jwt = runtime.props.AuthorizerConfiguration.CustomJWTAuthorizer;
    expect(JSON.stringify(jwt.DiscoveryUrl)).toContain('cognito-idp');
    expect(jwt.AllowedClients).toHaveLength(1);
  });

  it("filters harmful content in the model's reply as well as the user's message", () => {
    const [guardrail] = ofType('AWS::Bedrock::Guardrail');
    const filters = guardrail.props.ContentPolicyConfig.FiltersConfig as any[];
    expect(filters.length).toBeGreaterThanOrEqual(6);
    for (const f of filters) {
      expect([f.Type, f.InputStrength]).toEqual([f.Type, 'HIGH']);
      // A prompt attack is the user's; the model's reply isn't checked for one
      expect([f.Type, f.OutputStrength]).toEqual([
        f.Type,
        f.Type === 'PROMPT_ATTACK' ? 'NONE' : 'HIGH',
      ]);
    }
  });

  it('sends /api and /api/* to the API stage, and nothing else', () => {
    const [dist] = ofType('AWS::CloudFront::Distribution');
    const config = dist.props.DistributionConfig;
    const patterns = (config.CacheBehaviors as any[]).map(b => b.PathPattern).sort();
    expect(patterns).toEqual(['/api', '/api/*']);
    const apiOrigins = (config.Origins as any[]).filter(o => o.CustomOriginConfig);
    expect(apiOrigins.map(o => o.OriginPath)).toEqual([`/${API_STAGE}`]);
  });

  it('sets the account-level API Gateway logging role once', () => {
    expect(ofType('AWS::ApiGateway::Account')).toHaveLength(1);
  });

  it("creates API Gateway's execution log group itself, encrypted and kept a week", () => {
    const groups = ofType('AWS::Logs::LogGroup').filter(g =>
      JSON.stringify(g.props.LogGroupName ?? '').includes('API-Gateway-Execution-Logs_')
    );
    expect(groups).toHaveLength(1);
    expect(groups[0].props.KmsKeyId).toBeDefined();
    expect(groups[0].props.RetentionInDays).toBe(7);
    expect(JSON.stringify(groups[0].props.LogGroupName)).toContain(`/${API_STAGE}`);
  });

  it('creates no runtime endpoint besides the DEFAULT one AgentCore manages', () => {
    expect(ofType('AWS::BedrockAgentCore::RuntimeEndpoint')).toHaveLength(0);
  });

  it('lets the runtime search long-term memory, which describes the memory key', () => {
    // RetrieveMemoryRecords fails with "Missing permission for encryption key"
    // unless the role can call kms:DescribeKey through AgentCore; ListEvents
    // needs only Decrypt, so short-term memory works without it.
    const statements = ofType('AWS::IAM::Policy')
      .filter(r => r.where.startsWith('AgentCoreRuntimeStack/'))
      .flatMap(r => r.props.PolicyDocument.Statement as any[]);
    const memoryKey = statements.filter(st => {
      const via = st.Condition?.StringEquals?.['kms:ViaService'];
      return typeof via === 'string'
        ? via.startsWith('bedrock-agentcore.')
        : JSON.stringify(via ?? '').includes('bedrock-agentcore.');
    });
    expect(memoryKey).toHaveLength(1);
    expect([memoryKey[0].Action].flat()).toEqual(
      expect.arrayContaining(['kms:Decrypt', 'kms:GenerateDataKey', 'kms:DescribeKey'])
    );
  });

  it('watches the API and the chat function by the names they are deployed with', () => {
    const [api] = ofType('AWS::ApiGateway::RestApi');
    expect(api.props.Name).toBe(API_NAME);
    const [stage] = ofType('AWS::ApiGateway::Stage');
    expect(stage.props.StageName).toBe(API_STAGE);
    const alarms = ofType('AWS::CloudWatch::Alarm');
    const apiAlarm = alarms.find(a => a.props.Namespace === 'AWS/ApiGateway')!;
    expect(apiAlarm.props.Dimensions).toEqual(
      expect.arrayContaining([
        { Name: 'ApiName', Value: API_NAME },
        { Name: 'Stage', Value: API_STAGE },
      ])
    );
    const duration = alarms.find(a => a.props.MetricName === 'Duration')!;
    expect(duration.props.Threshold).toBeLessThan(CHAT_FUNCTION_TIMEOUT.toMilliseconds());
    const [chat] = ofType('AWS::Lambda::Function').filter(
      f => f.props.FunctionName === 'AgentCoreApi-Chat'
    );
    expect(chat.props.Timeout).toBe(CHAT_FUNCTION_TIMEOUT.toSeconds());
  });
});

describe('explicit CORS origins', () => {
  let all: R[];
  beforeAll(() => {
    const app = synthApp({ CORS_ORIGINS: 'https://app.example.com, http://localhost:3000' });
    all = resources(app);
    app.cleanup();
  }, 180000);

  it('allows those origins, without credentials, with the headers the console sends', () => {
    const options = all.filter(
      r => r.type === 'AWS::ApiGateway::Method' && r.props.HttpMethod === 'OPTIONS'
    );
    expect(options.length).toBeGreaterThan(0);
    const headers = options[0].props.Integration.IntegrationResponses[0].ResponseParameters;
    expect(headers['method.response.header.Access-Control-Allow-Headers']).toContain(
      'X-AgentCore-Token'
    );
    expect(headers['method.response.header.Access-Control-Allow-Credentials']).toBeUndefined();
    expect(JSON.stringify(options[0].props)).not.toContain("'*'");
    const [chat] = all.filter(r => r.props.FunctionName === 'AgentCoreApi-Chat');
    expect(chat.props.Environment.Variables.ALLOWED_ORIGINS).toBe(
      'https://app.example.com,http://localhost:3000'
    );
  });
});

describe('settings from an .env file', () => {
  it('reads the file DOTENV_CONFIG_PATH names, and only that one', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'kb-rag-env-'));
    try {
      const file = path.join(dir, '.env');
      writeFileSync(file, 'AGENTCORE_MODEL_ID=global.anthropic.claude-sonnet-5-5\n');
      const app = synthApp({ DOTENV_CONFIG_PATH: file });
      try {
        const runtime = Object.values<any>(
          app.templates.AgentCoreRuntimeStack.Resources ?? {}
        ).find(r => r.Type === 'AWS::BedrockAgentCore::Runtime');
        expect(runtime.Properties.EnvironmentVariables.MODEL_ID).toBe(
          'global.anthropic.claude-sonnet-5-5'
        );
      } finally {
        app.cleanup();
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 180000);
});

describe('configuration that would deploy something wrong', () => {
  it('refuses a wildcard CORS origin', () => {
    expect(() => synthApp({ CORS_ORIGINS: '*' })).toThrow();
  }, 180000);

  it('refuses to guess a Region', () => {
    expect(() =>
      synthApp({
        AWS_REGION: undefined,
        AWS_DEFAULT_REGION: undefined,
        CDK_DEFAULT_REGION: undefined,
      })
    ).toThrow();
  }, 180000);
});
