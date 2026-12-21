import * as kms from 'aws-cdk-lib/aws-kms';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import { Construct } from 'constructs';

export const PARAM_PREFIX = '/AgentCoreTemplate';

/**
 * The template's customer managed KMS key, created by the storage stack.
 * A stack that calls this must depend on the storage stack.
 */
export function importTemplateKey(scope: Construct, id = 'ImportedEncryptionKey'): kms.IKey {
  return kms.Key.fromKeyArn(
    scope,
    id,
    ssm.StringParameter.valueForStringParameter(scope, `${PARAM_PREFIX}/EncryptionKeyArn`)
  );
}

/**
 * The bucket that receives S3 server access logs, created by the storage
 * stack. Its bucket policy already lets S3 log delivery write to it.
 */
export function importAccessLogsBucket(
  scope: Construct,
  id = 'ImportedAccessLogsBucket'
): s3.IBucket {
  return s3.Bucket.fromBucketName(
    scope,
    id,
    ssm.StringParameter.valueForStringParameter(scope, `${PARAM_PREFIX}/AccessLogsBucketName`)
  );
}
