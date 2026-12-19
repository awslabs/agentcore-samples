/**
 * Stack dependency test
 *
 * Stacks pass values through SSM parameters (`/AgentCoreTemplate/...`). A stack
 * that reads a parameter must depend on the stack that writes it, or
 * `cdk deploy --all` can deploy the reader first and fail with "Unable to fetch
 * parameters". This synthesizes the whole app and checks every read.
 */

import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

type Manifest = {
  artifacts: Record<
    string,
    { type: string; dependencies?: string[]; properties?: { templateFile?: string } }
  >;
};

describe('stack dependencies', () => {
  let outdir: string;
  let manifest: Manifest;

  beforeAll(() => {
    outdir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-rag-synth-'));
    execFileSync('npx', ['--no-workspaces', 'ts-node', '--prefer-ts-exts', 'bin/app.ts'], {
      cwd: path.join(__dirname, '..'),
      env: {
        ...process.env,
        CDK_OUTDIR: outdir,
        CDK_DEFAULT_ACCOUNT: '111111111111',
        AWS_REGION: 'us-east-1',
        CDK_NAG_ENABLED: 'false',
        // Skip asset bundling: this test reads templates, not packages
        CDK_CONTEXT_JSON: JSON.stringify({
          'aws:cdk:bundling-stacks': [],
          'availability-zones:account=111111111111:region=us-east-1': ['us-east-1a', 'us-east-1b'],
        }),
      },
      stdio: ['ignore', 'ignore', 'inherit'],
    });
    manifest = JSON.parse(fs.readFileSync(path.join(outdir, 'manifest.json'), 'utf8'));
  }, 180000);

  afterAll(() => fs.rmSync(outdir, { recursive: true, force: true }));

  it('makes every stack that reads an SSM parameter depend on the stack that writes it', () => {
    const stacks = Object.entries(manifest.artifacts).filter(
      ([, a]) => a.type === 'aws:cloudformation:stack'
    );
    const writer: Record<string, string> = {};
    const reads: Record<string, string[]> = {};
    for (const [name, a] of stacks) {
      const t = JSON.parse(fs.readFileSync(path.join(outdir, a.properties!.templateFile!), 'utf8'));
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
      for (const d of manifest.artifacts[name]?.dependencies ?? []) {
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
