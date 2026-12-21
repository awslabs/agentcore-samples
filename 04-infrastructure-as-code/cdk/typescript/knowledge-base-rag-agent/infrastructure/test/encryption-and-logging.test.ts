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

  it('encrypts both DynamoDB tables with the template key', () => {
    const tables = ofType('AWS::DynamoDB::Table');
    expect(tables).toHaveLength(2);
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
    expect(buckets.length).toBeGreaterThanOrEqual(4);
  });
});
