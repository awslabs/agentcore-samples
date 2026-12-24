import { DEFAULT_API_URL } from './amplify-config';

// Utility to load configuration from config.json
let configCache: any = null;

export const loadConfig = async (): Promise<any> => {
  if (configCache) {
    return configCache;
  }

  try {
    const response = await fetch('/config.json');
    const config = await response.json();
    configCache = config;
    return config;
  } catch (error) {
    console.error('Failed to load config.json:', error);
    // Fallback to environment variables
    return {
      apiUrl: process.env.NEXT_PUBLIC_BEDROCK_AGENT_API_URL || process.env.NEXT_PUBLIC_API_ENDPOINT,
      userPoolId: process.env.NEXT_PUBLIC_COGNITO_USER_POOL_ID,
      userPoolClientId: process.env.NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID,
      identityPoolId: process.env.NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID,
      region: process.env.NEXT_PUBLIC_COGNITO_REGION || 'us-east-1',
    };
  }
};

export const getApiUrl = async (): Promise<string> => {
  const config = await loadConfig();
  // Default to the site's own /api path, never a fixed host: the request
  // carries the user's ID token.
  return config.NEXT_PUBLIC_BEDROCK_AGENT_API_URL || config.apiUrl || DEFAULT_API_URL;
};
