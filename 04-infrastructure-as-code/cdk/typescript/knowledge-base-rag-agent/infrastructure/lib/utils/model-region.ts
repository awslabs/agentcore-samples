/**
 * Geographic cross-Region inference profiles run only from Regions in their
 * geography: a us. profile can't be invoked from eu-west-1. global. profiles
 * and plain model IDs aren't checked here.
 */
const GEOGRAPHY: Record<string, RegExp> = {
  'us.': /^us-(?!gov-)/,
  'eu.': /^eu-/,
  'apac.': /^ap-/,
};

/** Why the model can't be used from the Region, or undefined when it can. */
export function modelRegionMismatch(modelId: string, region: string): string | undefined {
  for (const [prefix, regions] of Object.entries(GEOGRAPHY)) {
    if (modelId.startsWith(prefix) && !regions.test(region)) {
      return (
        `AGENTCORE_MODEL_ID ${modelId} is a ${prefix} inference profile, which can't be used ` +
        `from ${region}. Pick a profile for this Region's geography, or a global. one ` +
        '(docs/MODEL_CONFIGURATION.md).'
      );
    }
  }
  return undefined;
}
