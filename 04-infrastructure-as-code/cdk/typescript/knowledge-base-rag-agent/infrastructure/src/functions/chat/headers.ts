// Kept separate from index.ts so it has no AWS SDK imports and unit tests can load it.
/**
 * Read a request header by name, ignoring case. HTTP header names are
 * case-insensitive and API Gateway passes them through as the client sent them.
 */
export function getHeader(
  headers: Record<string, string | undefined> | null | undefined,
  name: string
): string | undefined {
  const wanted = name.toLowerCase();
  for (const [key, value] of Object.entries(headers ?? {})) {
    if (key.toLowerCase() === wanted) return value;
  }
  return undefined;
}
