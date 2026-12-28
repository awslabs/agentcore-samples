import { MAX_PROMPT_LENGTH, validateChatInput } from '../../utils/validation';

describe('validateChatInput', () => {
  it('accepts code, URLs and markup-looking text as typed', () => {
    for (const prompt of [
      'a/b = c',
      'what does <div class="x"> do?',
      'https://example.com/?q=1',
      'x == y',
    ]) {
      expect(validateChatInput(prompt)).toEqual({ valid: true });
    }
  });

  it('rejects an empty or blank prompt', () => {
    expect(validateChatInput('').valid).toBe(false);
    expect(validateChatInput('   \n ').valid).toBe(false);
  });

  it('measures length on the prompt itself, not an encoded copy', () => {
    // 4000 slashes would have been 24000 characters once HTML-encoded
    expect(validateChatInput('/'.repeat(MAX_PROMPT_LENGTH)).valid).toBe(true);
    expect(validateChatInput('a'.repeat(MAX_PROMPT_LENGTH + 1)).valid).toBe(false);
  });
});
