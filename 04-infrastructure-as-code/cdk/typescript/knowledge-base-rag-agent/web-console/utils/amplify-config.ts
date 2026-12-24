import { Amplify, type ResourcesConfig } from 'aws-amplify';
import { cognitoUserPoolsTokenProvider } from 'aws-amplify/auth/cognito';
import { sessionStorage } from 'aws-amplify/utils';

/** The API path CloudFront routes to API Gateway, on the site's own origin */
export const DEFAULT_API_URL = '/api';

/** Settings from config.json (deployed by CDK), or NEXT_PUBLIC_* variables */
export interface WebConfig {
  NEXT_PUBLIC_COGNITO_REGION?: string;
  NEXT_PUBLIC_COGNITO_USER_POOL_ID?: string;
  NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID?: string;
  NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID?: string;
  NEXT_PUBLIC_BEDROCK_AGENT_API_URL?: string;
  region?: string;
  userPoolId?: string;
  userPoolClientId?: string;
  identityPoolId?: string;
  apiUrl?: string;
}

/** Settings from the build's NEXT_PUBLIC_* variables, for local development */
export const envConfig = (): WebConfig => ({
  NEXT_PUBLIC_COGNITO_REGION: process.env.NEXT_PUBLIC_COGNITO_REGION,
  NEXT_PUBLIC_COGNITO_USER_POOL_ID: process.env.NEXT_PUBLIC_COGNITO_USER_POOL_ID,
  NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID:
    process.env.NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID,
  NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID: process.env.NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID,
  NEXT_PUBLIC_BEDROCK_AGENT_API_URL: process.env.NEXT_PUBLIC_BEDROCK_AGENT_API_URL,
});

/**
 * Amplify settings for this deployment, or null when the Cognito settings are
 * missing. With no API URL configured, the API is the site's own /api path:
 * never a fixed host, which would receive the user's ID token.
 */
export function buildAmplifyConfig(config: WebConfig): ResourcesConfig | null {
  const userPoolId = config.NEXT_PUBLIC_COGNITO_USER_POOL_ID || config.userPoolId;
  const userPoolClientId =
    config.NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID || config.userPoolClientId;
  if (!userPoolId || !userPoolClientId) return null;

  const identityPoolId = config.NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID || config.identityPoolId;
  const API = {
    REST: {
      AgentCoreApi: {
        endpoint: config.NEXT_PUBLIC_BEDROCK_AGENT_API_URL || config.apiUrl || DEFAULT_API_URL,
        region: config.NEXT_PUBLIC_COGNITO_REGION || config.region || 'us-east-1',
      },
    },
  };
  if (identityPoolId) {
    return { Auth: { Cognito: { userPoolId, userPoolClientId, identityPoolId } }, API };
  }
  return { Auth: { Cognito: { userPoolId, userPoolClientId } }, API };
}

/**
 * Configure Amplify. Returns false when the Cognito settings are missing.
 *
 * Tokens go in sessionStorage instead of Amplify's default localStorage, so
 * they last only as long as the browser tab and are not shared across tabs.
 */
export function configureAmplify(config: WebConfig): boolean {
  const amplifyConfig = buildAmplifyConfig(config);
  if (!amplifyConfig) return false;
  Amplify.configure(amplifyConfig);
  cognitoUserPoolsTokenProvider.setKeyValueStorage(sessionStorage);
  return true;
}
