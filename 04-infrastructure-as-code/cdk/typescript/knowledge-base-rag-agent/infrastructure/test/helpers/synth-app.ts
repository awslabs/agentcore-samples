/**
 * Synthesizes the whole app into a temp directory, without asset bundling or
 * AWS credentials, for tests that check properties across every stack.
 */

import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

export type StackArtifact = {
  type: string;
  dependencies?: string[];
  properties?: { templateFile?: string };
};

export interface SynthesizedApp {
  outdir: string;
  artifacts: Record<string, StackArtifact>;
  /** Stack name to parsed CloudFormation template */
  templates: Record<string, { Resources?: Record<string, any>; Parameters?: Record<string, any> }>;
  cleanup(): void;
}

/** Synthesize the app; `env` adds or overrides environment variables (undefined unsets). */
export function synthApp(env: Record<string, string | undefined> = {}): SynthesizedApp {
  const outdir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-rag-synth-'));
  execFileSync('npx', ['ts-node', '--prefer-ts-exts', 'bin/app.ts'], {
    cwd: path.join(__dirname, '..', '..'),
    env: {
      ...process.env,
      CDK_OUTDIR: outdir,
      CDK_DEFAULT_ACCOUNT: '111111111111',
      AWS_REGION: 'us-east-1',
      CDK_NAG_ENABLED: 'false',
      ...env,
      // Skip asset bundling: these tests read templates, not packages
      CDK_CONTEXT_JSON: JSON.stringify({
        'aws:cdk:bundling-stacks': [],
        'availability-zones:account=111111111111:region=us-east-1': ['us-east-1a', 'us-east-1b'],
      }),
    },
    stdio: ['ignore', 'ignore', 'inherit'],
  });
  const manifest = JSON.parse(fs.readFileSync(path.join(outdir, 'manifest.json'), 'utf8'));
  const artifacts: Record<string, StackArtifact> = manifest.artifacts;
  const templates: SynthesizedApp['templates'] = {};
  for (const [name, a] of Object.entries(artifacts)) {
    if (a.type === 'aws:cloudformation:stack') {
      templates[name] = JSON.parse(
        fs.readFileSync(path.join(outdir, a.properties!.templateFile!), 'utf8')
      );
    }
  }
  return {
    outdir,
    artifacts,
    templates,
    cleanup: () => fs.rmSync(outdir, { recursive: true, force: true }),
  };
}
