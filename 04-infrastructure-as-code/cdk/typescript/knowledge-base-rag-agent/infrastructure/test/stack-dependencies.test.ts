/**
 * Stack dependency test
 *
 * Stacks pass values through SSM parameters (`/AgentCoreTemplate/...`). A stack
 * that reads a parameter must depend on the stack that writes it, or
 * `cdk deploy --all` can deploy the reader first and fail with "Unable to fetch
 * parameters". This synthesizes the whole app and checks every read.
 */

import { synthApp, SynthesizedApp } from './helpers/synth-app';

describe('stack dependencies', () => {
  let app: SynthesizedApp;

  beforeAll(() => {
    app = synthApp();
  }, 180000);

  afterAll(() => app?.cleanup());

  it('makes every stack that reads an SSM parameter depend on the stack that writes it', () => {
    const stacks = Object.entries(app.templates);
    const writer: Record<string, string> = {};
    const reads: Record<string, string[]> = {};
    for (const [name, t] of stacks) {
      for (const r of Object.values<{ Type: string; Properties?: { Name?: unknown } }>(
        t.Resources ?? {}
      )) {
        if (r.Type === 'AWS::SSM::Parameter' && typeof r.Properties?.Name === 'string') {
          writer[r.Properties.Name] = name;
        }
      }
      reads[name] = Object.values<{ Type: string; Default?: string }>(t.Parameters ?? {})
        .filter(
          p =>
            p.Type.startsWith('AWS::SSM::Parameter::Value') &&
            p.Default?.startsWith('/AgentCoreTemplate/')
        )
        .map(p => p.Default!);
    }

    const deps = (name: string, seen = new Set<string>()): Set<string> => {
      for (const d of app.artifacts[name]?.dependencies ?? []) {
        if (!seen.has(d)) {
          seen.add(d);
          deps(d, seen);
        }
      }
      return seen;
    };

    const missing: string[] = [];
    for (const [reader, params] of Object.entries(reads)) {
      const upstream = deps(reader);
      for (const p of params) {
        const w = writer[p];
        if (!w) missing.push(`${reader} reads ${p}, which no stack writes`);
        else if (w !== reader && !upstream.has(w))
          missing.push(`${reader} reads ${p} but does not depend on ${w}`);
      }
    }
    expect(missing).toEqual([]);
    // Positive control: the check saw real reads
    expect(Object.values(reads).flat().length).toBeGreaterThan(5);
  });
});
