/**
 * Request security test
 *
 * Synthesizes every stack and checks how requests are authenticated, logged
 * and served: the agent receives the validated access token, the health
 * checks run no code, and CloudFront logs access and sends security headers.
 */

import { synthApp, SynthesizedApp } from './helpers/synth-app';

describe('request security', () => {
  let app: SynthesizedApp;
  const all: { where: string; type: string; props: any }[] = [];

  beforeAll(() => {
    app = synthApp();
    for (const [stack, t] of Object.entries(app.templates)) {
      for (const [id, r] of Object.entries<any>(t.Resources ?? {})) {
        all.push({ where: `${stack}/${id}`, type: r.Type, props: r.Properties ?? {} });
      }
    }
  }, 180000);

  afterAll(() => app?.cleanup());

  const ofType = (type: string) => all.filter(r => r.type === type);

  it('forwards the validated Authorization header to the agent', () => {
    const [runtime] = ofType('AWS::BedrockAgentCore::Runtime');
    expect(runtime.props.RequestHeaderConfiguration).toEqual({
      RequestHeaderAllowlist: ['Authorization'],
    });
  });

  it('applies a versioned guardrail with prompt attack and profanity filters', () => {
    const [g] = ofType('AWS::Bedrock::Guardrail');
    const filters = g.props.ContentPolicyConfig.FiltersConfig;
    expect(filters).toContainEqual({
      Type: 'PROMPT_ATTACK',
      InputStrength: 'HIGH',
      OutputStrength: 'NONE',
    });
    expect(g.props.WordPolicyConfig.ManagedWordListsConfig).toEqual([{ Type: 'PROFANITY' }]);
    const pii = g.props.SensitiveInformationPolicyConfig.PiiEntitiesConfig;
    expect(pii).toContainEqual({ Type: 'AWS_SECRET_KEY', Action: 'BLOCK' });
    expect(pii).toContainEqual({ Type: 'EMAIL', Action: 'ANONYMIZE' });
    expect(g.props.KmsKeyArn).toBeDefined();
    expect(ofType('AWS::Bedrock::GuardrailVersion')).toHaveLength(1);
    const [runtime] = ofType('AWS::BedrockAgentCore::Runtime');
    expect(Object.keys(runtime.props.EnvironmentVariables)).toEqual(
      expect.arrayContaining([
        'GUARDRAIL_ID',
        'GUARDRAIL_VERSION',
        'COGNITO_USER_POOL_ID',
        'COGNITO_CLIENT_ID',
      ])
    );
    // Chat text stays out of traces
    expect(
      runtime.props.EnvironmentVariables.OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT
    ).toBe('false');
    expect(runtime.props.EnvironmentVariables.OTEL_SEMCONV_STABILITY_OPT_IN).toBe(
      'gen_ai_latest_experimental,gen_ai_unredacted_attributes='
    );
  });

  it('answers health checks from API Gateway, with no Lambda behind them', () => {
    const resources = ofType('AWS::ApiGateway::Resource');
    const ids = new Set(
      resources
        .filter(r => ['health', 'auth-health'].includes(r.props.PathPart))
        .map(r => r.where.split('/')[1])
    );
    expect(ids.size).toBe(2);
    const methods = ofType('AWS::ApiGateway::Method').filter(m => ids.has(m.props.ResourceId?.Ref));
    expect(methods).toHaveLength(2);
    for (const m of methods) expect(m.props.Integration.Type).toBe('MOCK');
  });

  it('validates the chat request body in API Gateway', () => {
    const [model] = ofType('AWS::ApiGateway::Model');
    expect(model.props.Schema.required).toEqual(['message']);
    expect(model.props.Schema.additionalProperties).toBe(false);
    expect(model.props.Schema.properties.message.maxLength).toBe(4000);
    expect(model.props.Schema.properties.sessionId.type).toBe('string');
    // Every POST route takes that body; none may skip validation
    const posts = ofType('AWS::ApiGateway::Method').filter(m => m.props.HttpMethod === 'POST');
    expect(posts.length).toBeGreaterThanOrEqual(2);
    for (const m of posts) {
      expect(m.props.RequestModels?.['application/json']).toBeDefined();
      expect(m.props.RequestValidatorId).toBeDefined();
    }
  });

  it('delivers CloudFront access logs to an encrypted log group', () => {
    const sources = ofType('AWS::Logs::DeliverySource').filter(s =>
      JSON.stringify(s.props.ResourceArn).includes(':distribution/')
    );
    expect(sources).toHaveLength(1);
    expect(sources[0].props.LogType).toBe('ACCESS_LOGS');
    const sourceName = sources[0].props.Name;
    const deliveries = ofType('AWS::Logs::Delivery').filter(
      d => d.props.DeliverySourceName === sourceName
    );
    expect(deliveries).toHaveLength(1);
    const destId = deliveries[0].props.DeliveryDestinationArn['Fn::GetAtt'][0];
    const dest = all.find(r => r.where.endsWith(`/${destId}`))!;
    const groupId = dest.props.DestinationResourceArn['Fn::GetAtt'][0];
    const group = all.find(r => r.where.endsWith(`/${groupId}`));
    expect(group?.props.KmsKeyId).toBeDefined();
  });

  it('denies publishing to the alert topic without TLS', () => {
    const policies = ofType('AWS::SNS::TopicPolicy');
    const denies = policies.flatMap(p =>
      p.props.PolicyDocument.Statement.filter(
        (s: any) => s.Effect === 'Deny' && s.Condition?.Bool?.['aws:SecureTransport'] === 'false'
      )
    );
    expect(denies.length).toBeGreaterThanOrEqual(1);
  });

  it('lets the agent record and read memory, and search only per-actor namespaces', () => {
    const statements = ofType('AWS::IAM::Policy')
      .filter(p => p.where.startsWith('AgentCoreRuntimeStack/'))
      .flatMap(p => p.props.PolicyDocument.Statement);
    const memoryActions = statements
      .flatMap((s: any) => [s.Action].flat())
      .filter((a: string) => /^bedrock-agentcore:\w*(Events?|MemoryRecords?)$/.test(a))
      .sort();
    expect(memoryActions).toEqual([
      'bedrock-agentcore:CreateEvent',
      'bedrock-agentcore:ListEvents',
      'bedrock-agentcore:RetrieveMemoryRecords',
    ]);
    const retrieve = statements.find((s: any) =>
      [s.Action].flat().includes('bedrock-agentcore:RetrieveMemoryRecords')
    );
    expect(retrieve.Condition).toEqual({
      StringLike: {
        'bedrock-agentcore:namespace': ['/actors/*/facts', '/actors/*/preferences'],
      },
    });
  });

  it('keeps every long-term memory namespace under the actor', () => {
    const [memory] = ofType('AWS::BedrockAgentCore::Memory');
    const namespaces = JSON.stringify(memory.props.MemoryStrategies);
    const found = [...namespaces.matchAll(/"Namespaces":\[([^\]]*)\]/g)].flatMap(m =>
      JSON.parse(`[${m[1]}]`)
    );
    expect(found.sort()).toEqual([
      '/actors/{actorId}/facts',
      '/actors/{actorId}/preferences',
      '/actors/{actorId}/sessions/{sessionId}',
    ]);
  });

  it('passes API errors through CloudFront unchanged', () => {
    const [dist] = ofType('AWS::CloudFront::Distribution');
    expect(dist.props.DistributionConfig.CustomErrorResponses).toBeUndefined();
    const assoc = dist.props.DistributionConfig.DefaultCacheBehavior.FunctionAssociations;
    expect(assoc).toHaveLength(1);
    expect(assoc[0].EventType).toBe('viewer-request');
    for (const b of dist.props.DistributionConfig.CacheBehaviors) {
      expect(b.FunctionAssociations).toBeUndefined();
    }
  });

  it('maps page paths to the static export files, and leaves files and the API alone', () => {
    const [fn] = ofType('AWS::CloudFront::Function');
    // eslint-disable-next-line @typescript-eslint/no-implied-eval -- the function's own synthesized code
    const handler = new Function(`${fn.props.FunctionCode}; return handler;`)();
    const route = (uri: string) => handler({ request: { uri } }).uri;
    expect(route('/')).toBe('/index.html');
    expect(route('/chat/')).toBe('/chat/index.html');
    expect(route('/chat')).toBe('/chat/index.html');
    expect(route('/config.json')).toBe('/config.json');
    expect(route('/_next/static/chunks/main-abc.js')).toBe('/_next/static/chunks/main-abc.js');
  });

  it('sends HSTS, a content security policy and other security headers', () => {
    const policies = ofType('AWS::CloudFront::ResponseHeadersPolicy');
    expect(policies).toHaveLength(1);
    const h = policies[0].props.ResponseHeadersPolicyConfig.SecurityHeadersConfig;
    expect(h.StrictTransportSecurity.AccessControlMaxAgeSec).toBe(31536000);
    expect(h.FrameOptions.FrameOption).toBe('DENY');
    expect(h.ContentTypeOptions).toBeDefined();
    // Site and API share one origin: no CORS unless origins are passed in
    expect(policies[0].props.ResponseHeadersPolicyConfig.CorsConfig).toBeUndefined();
    const csp = h.ContentSecurityPolicy.ContentSecurityPolicy;
    expect(csp).toContain("script-src 'self'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).not.toMatch(/script-src[^;]*unsafe/);
  });
});
