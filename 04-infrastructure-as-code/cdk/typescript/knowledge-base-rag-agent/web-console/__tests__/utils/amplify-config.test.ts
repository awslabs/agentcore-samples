/**
 * Amplify configuration: the API is never a fixed host (the request carries
 * the ID token), and Cognito tokens are kept in sessionStorage.
 */

jest.mock('aws-amplify', () => ({ Amplify: { configure: jest.fn() } }));
jest.mock('aws-amplify/auth/cognito', () => ({
  cognitoUserPoolsTokenProvider: { setKeyValueStorage: jest.fn() },
}));
jest.mock('aws-amplify/utils', () => ({ sessionStorage: { name: 'sessionStorage' } }));

import { Amplify } from 'aws-amplify';
import { cognitoUserPoolsTokenProvider } from 'aws-amplify/auth/cognito';
import { sessionStorage } from 'aws-amplify/utils';
import { buildAmplifyConfig, configureAmplify, DEFAULT_API_URL } from '../../utils/amplify-config';
import { getApiUrl } from '../../utils/config';

const cognito = { userPoolId: 'us-east-1_pool', userPoolClientId: 'client' };

describe('buildAmplifyConfig', () => {
  it('uses the configured API URL', () => {
    const c = buildAmplifyConfig({ ...cognito, apiUrl: '/api' });
    expect(c?.API?.REST?.AgentCoreApi?.endpoint).toBe('/api');
  });

  it('falls back to the same-origin /api path, not a fixed host', () => {
    const c = buildAmplifyConfig(cognito);
    expect(c?.API?.REST?.AgentCoreApi?.endpoint).toBe(DEFAULT_API_URL);
    expect(DEFAULT_API_URL).toBe('/api');
  });

  it('returns null without Cognito settings', () => {
    expect(buildAmplifyConfig({ apiUrl: '/api' })).toBeNull();
  });
});

describe('configureAmplify', () => {
  beforeEach(() => jest.clearAllMocks());

  it('keeps tokens in sessionStorage', () => {
    expect(configureAmplify(cognito)).toBe(true);
    expect(Amplify.configure).toHaveBeenCalledTimes(1);
    expect(cognitoUserPoolsTokenProvider.setKeyValueStorage).toHaveBeenCalledWith(sessionStorage);
  });

  it('configures nothing without Cognito settings', () => {
    expect(configureAmplify({})).toBe(false);
    expect(Amplify.configure).not.toHaveBeenCalled();
  });
});

describe('getApiUrl', () => {
  it('falls back to /api when config.json has no API URL', async () => {
    global.fetch = jest.fn().mockResolvedValue({ json: async () => ({}) }) as jest.Mock;
    await expect(getApiUrl()).resolves.toBe('/api');
  });
});
