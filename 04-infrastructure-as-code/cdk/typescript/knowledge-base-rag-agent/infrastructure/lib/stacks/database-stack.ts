import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import { importTemplateKey } from '../utils/shared-resources';

/** The sessions table's name; scripts/preflight.sh checks for it by this name. */
export const SESSIONS_TABLE_NAME = 'AgentCore-Sessions';

export class DatabaseStack extends cdk.Stack {
  public readonly tables: {
    [key: string]: dynamodb.Table;
  };

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    // Set parameter prefix for SSM parameters
    const paramPrefix = '/AgentCoreTemplate';

    // The table is encrypted with the template's customer managed key
    const encryptionKey = importTemplateKey(this);

    // Conversation turns live in AgentCore Memory (agent/src/memory.py). This
    // table records only which user owns each chat session: sessionId, userId
    // and the time of its last turn (src/functions/chat/index.ts).
    this.tables = {
      sessions: new dynamodb.Table(this, 'SessionsTable', {
        tableName: SESSIONS_TABLE_NAME,
        partitionKey: { name: 'sessionId', type: dynamodb.AttributeType.STRING },
        billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
        removalPolicy: cdk.RemovalPolicy.RETAIN,
        pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
        encryption: dynamodb.TableEncryption.CUSTOMER_MANAGED,
        encryptionKey,
      }),
    };

    // Store table names in SSM Parameter Store
    for (const [name, table] of Object.entries(this.tables)) {
      new ssm.StringParameter(this, `${name}TableNameParameter`, {
        parameterName: `${paramPrefix}/Tables/${name}TableName`,
        description: `${name} table name`,
        stringValue: table.tableName,
      });
    }

    // Outputs
    for (const [name, table] of Object.entries(this.tables)) {
      new cdk.CfnOutput(this, `${name}TableName`, {
        value: table.tableName,
        description: `${name} table name`,
        exportName: `${this.stackName}-${name}TableName`,
      });
    }

    // Tag all resources
    cdk.Tags.of(this).add('Project', 'AgentCoreTemplate');
  }
}
