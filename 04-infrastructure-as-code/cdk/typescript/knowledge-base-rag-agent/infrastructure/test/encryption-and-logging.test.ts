/**
 * Encryption and access logging test
 *
 * Synthesizes every stack and checks that each resource holding data is
 * encrypted with the template's customer managed key, and that every S3
 * bucket except the access logs bucket sends server access logs.
 */

import { synthApp, SynthesizedApp } from './helpers/synth-app';

const KEY_PARAM = /EncryptionKeyArn|EncryptionKey[0-9A-F]{8}/;

describe('encryption and access logging', () => {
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
  const usesKey = (v: unknown) => v !== undefined && KEY_PARAM.test(JSON.stringify(v));

  it('encrypts every log group with the template key', () => {
    const groups = ofType('AWS::Logs::LogGroup');
    expect(groups.length).toBeGreaterThanOrEqual(4);
    expect(groups.filter(g => !usesKey(g.props.KmsKeyId)).map(g => g.where)).toEqual([]);
  });

  it('gives every Lambda function an encrypted log group', () => {
    // CDK's own singleton handlers (S3 auto-delete) take no log group setting;
    // they log only bucket names during deploy and destroy.
    const exempt = /CustomS3AutoDeleteObjectsCustomResourceProvider/;
    const groups = new Map(
      all.filter(r => r.type === 'AWS::Logs::LogGroup').map(g => [g.where.split('/')[1], g])
    );
    const fns = ofType('AWS::Lambda::Function').filter(f => !exempt.test(f.where));
    expect(fns.length).toBeGreaterThanOrEqual(4);
    const missing = fns
      .filter(f => {
        const ref = f.props.LoggingConfig?.LogGroup?.Ref;
        const group = ref && groups.get(ref);
        return !group || !usesKey(group.props.KmsKeyId);
      })
      .map(f => f.where);
    expect(missing).toEqual([]);
  });

  it('encrypts and limits retention of the agent runtime endpoint log groups', () => {
    // AgentCore creates the DEFAULT group itself, so custom resources create
    // each group if missing and then set the key and retention on it
    // Each call is a JSON string, joined around tokens such as the runtime ID
    const callJson = (create: any): string =>
      typeof create === 'string'
        ? create
        : create['Fn::Join'][1].map((p: unknown) => (typeof p === 'string' ? p : 'TOKEN')).join('');
    const calls = ofType('Custom::AWS')
      .map(r => JSON.parse(callJson(r.props.Create)))
      .filter((c: any) => c.service === 'CloudWatchLogs');
    const byAction = (a: string) => calls.filter((c: any) => c.action === a);
    // One endpoint, the DEFAULT one the chat Lambda calls
    expect(byAction('createLogGroup')).toHaveLength(1);
    expect(byAction('associateKmsKey')).toHaveLength(1);
    expect(byAction('putRetentionPolicy')).toHaveLength(1);
    expect(byAction('createLogGroup')[0].parameters.logGroupName).toMatch(/-DEFAULT$/);
    for (const c of byAction('putRetentionPolicy')) expect(c.parameters.retentionInDays).toBe(7);
    for (const c of byAction('createLogGroup')) {
      expect(c.ignoreErrorCodesMatching).toBe('ResourceAlreadyExistsException');
    }
    // AssociateKmsKey needs kms:DescribeKey on the key for the calling role
    const crActions = ofType('AWS::IAM::Policy')
      .filter(p => p.where.startsWith('AgentCoreRuntimeStack/EndpointLogGroup'))
      .flatMap(p => p.props.PolicyDocument.Statement)
      .flatMap((st: any) => [st.Action].flat());
    expect(crActions).toEqual(expect.arrayContaining(['logs:AssociateKmsKey', 'kms:DescribeKey']));
    // No LogGroup resource for them: it would race AgentCore and fail on create
    const raced = ofType('AWS::Logs::LogGroup').filter(g =>
      JSON.stringify(g.props.LogGroupName ?? '').includes('/aws/bedrock-agentcore/runtimes/')
    );
    expect(raced).toEqual([]);
  });

  it('runs every template Lambda on a supported Node.js runtime', () => {
    // CDK's own handlers pick their runtime; check the template's functions and layer
    const cdkOwned = /CustomS3AutoDeleteObjects|CustomCDKBucketDeployment|Providerframework/;
    const fns = ofType('AWS::Lambda::Function').filter(f => !cdkOwned.test(f.where));
    expect(fns.length).toBeGreaterThanOrEqual(2);
    expect(
      fns.filter(f => f.props.Runtime !== 'nodejs24.x').map(f => `${f.where} ${f.props.Runtime}`)
    ).toEqual([]);
    for (const l of ofType('AWS::Lambda::LayerVersion').filter(x => !cdkOwned.test(x.where))) {
      expect(l.props.CompatibleRuntimes ?? []).not.toEqual(expect.arrayContaining(['nodejs18.x']));
      expect(l.props.CompatibleRuntimes ?? []).not.toEqual(expect.arrayContaining(['nodejs20.x']));
    }
  });

  it('lets only administrators create Cognito users', () => {
    const pools = ofType('AWS::Cognito::UserPool');
    expect(pools).toHaveLength(1);
    expect(pools[0].props.AdminCreateUserConfig).toMatchObject({ AllowAdminCreateUserOnly: true });
  });

  it('ships config.json in the same deployment as the site', () => {
    // A pruning deployment deletes files outside its sources, so config.json
    // must be one of the site deployment's sources, not a separate deployment.
    const deployments = ofType('Custom::CDKBucketDeployment');
    expect(deployments).toHaveLength(1);
    expect(deployments[0].props.Prune).not.toBe(false);
    expect(deployments[0].props.SourceObjectKeys).toHaveLength(2);
  });

  it('encrypts the sessions table with the template key', () => {
    const tables = ofType('AWS::DynamoDB::Table');
    expect(tables).toHaveLength(1);
    expect(tables[0].props.TableName).toBe('AgentCore-Sessions');
    for (const t of tables) {
      expect(t.props.SSESpecification).toMatchObject({ SSEEnabled: true, SSEType: 'KMS' });
      expect(usesKey(t.props.SSESpecification.KMSMasterKeyId)).toBe(true);
    }
  });

  it('encrypts the secret and the alert topic with the template key', () => {
    for (const type of ['AWS::SecretsManager::Secret', 'AWS::SNS::Topic']) {
      const found = ofType(type);
      expect(found.length).toBeGreaterThan(0);
      for (const r of found) expect(usesKey(r.props.KmsKeyId ?? r.props.KmsMasterKeyId)).toBe(true);
    }
  });

  it('empties every bucket that cdk destroy deletes, so destroy does not fail', () => {
    // A bucket deleted with the stack must have CDK's auto-delete custom
    // resource; otherwise CloudFormation fails on a non-empty bucket
    const notEmptied: string[] = [];
    for (const [stack, t] of Object.entries(app.templates)) {
      const resources = Object.entries<any>(t.Resources ?? {});
      const emptied = new Set(
        resources
          .filter(([, r]) => r.Type === 'Custom::S3AutoDeleteObjects')
          .map(([, r]) => r.Properties?.BucketName?.Ref)
      );
      for (const [id, r] of resources) {
        if (r.Type === 'AWS::S3::Bucket' && r.DeletionPolicy === 'Delete' && !emptied.has(id)) {
          notEmptied.push(`${stack}/${id}`);
        }
      }
    }
    expect(notEmptied).toEqual([]);
  });

  it('sends server access logs from every bucket except the log bucket itself', () => {
    const buckets = ofType('AWS::S3::Bucket');
    const logBucket = buckets.filter(b => b.where.includes('AccessLogsBucket'));
    expect(logBucket).toHaveLength(1);
    expect(logBucket[0].props.BucketEncryption.ServerSideEncryptionConfiguration[0]).toMatchObject({
      ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' },
    });
    const missing = buckets
      .filter(b => !b.where.includes('AccessLogsBucket'))
      .filter(b => !b.props.LoggingConfiguration?.DestinationBucketName)
      .map(b => b.where);
    expect(missing).toEqual([]);
    // Access logs, knowledge base documents, the site: a check that found
    // none would pass on nothing
    expect(buckets.length).toBeGreaterThanOrEqual(3);
  });
});
