/**
 * getHeader Tests
 *
 * The chat Lambda must find X-AgentCore-Token whatever case the client used.
 */

import { getHeader } from '../../../src/functions/chat/headers';

describe('getHeader', () => {
  it.each(['X-AgentCore-Token', 'x-agentcore-token', 'X-Agentcore-Token', 'X-AGENTCORE-TOKEN'])(
    'finds the header sent as %s',
    sent => {
      expect(getHeader({ [sent]: 'tok', Other: 'x' }, 'X-AgentCore-Token')).toBe('tok');
    }
  );

  it('returns undefined when the header is absent or headers are null', () => {
    expect(getHeader({ Authorization: 'Bearer a' }, 'X-AgentCore-Token')).toBeUndefined();
    expect(getHeader(null, 'X-AgentCore-Token')).toBeUndefined();
  });
});
