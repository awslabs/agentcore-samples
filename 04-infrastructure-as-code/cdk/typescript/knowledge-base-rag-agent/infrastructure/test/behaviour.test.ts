/**
 * What the deployed sample does, as opposed to how it is secured: which API
 * routes exist, CORS, the runtime endpoint, monitoring and the Region.
 */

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
