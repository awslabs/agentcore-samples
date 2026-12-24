/** Validation of the chat prompt the console sends. */

/** Longest prompt the chat API and the agent accept (MAX_PROMPT_LENGTH in the agent). */
export const MAX_PROMPT_LENGTH = 4000;

/**
 * Validate a chat prompt as typed. The prompt is sent to the agent unchanged:
 * encoding it here would change what the model reads ("a/b" would arrive as
 * "a&#x2F;b"). Display is safe without it, because React escapes the user's
 * own text and replies render as Markdown with raw HTML disabled
 * (components/MessageContent.tsx).
 * @param input - The prompt as typed
 * @returns Validation result with error message if invalid
 */
export const validateChatInput = (input: string): { valid: boolean; error?: string } => {
  const prompt = (input || '').trim();

  if (prompt.length === 0) {
    return { valid: false, error: 'Message cannot be empty' };
  }

  if (prompt.length > MAX_PROMPT_LENGTH) {
    return { valid: false, error: `Message too long (maximum ${MAX_PROMPT_LENGTH} characters)` };
  }

  return { valid: true };
};
