/**
 * upload-documents.sh Tests
 *
 * Everything uploaded is searchable by every signed-in user, so the script
 * must upload only regular files inside the chosen directory: it refuses a
 * directory that is or contains a symlink, and never follows one.
 */

import { spawnSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

const sampleRoot = path.join(__dirname, '..', '..', '..', '..');
const script = path.join(sampleRoot, 'scripts', 'upload-documents.sh');

describe('upload-documents.sh', () => {
  let root: string;
  let calls: string;

  beforeEach(() => {
    root = fs.mkdtempSync(path.join(os.tmpdir(), 'upload-docs-test-'));
    calls = path.join(root, 'aws-calls.log');
    // A fake aws that records each call and answers the stack-output lookups
    const bin = path.join(root, 'bin');
    fs.mkdirSync(bin);
    fs.writeFileSync(
      path.join(bin, 'aws'),
      `#!/bin/sh\necho "$*" >> "${calls}"\ncase "$*" in *describe-stacks*) echo fake-value ;; *start-ingestion-job*) echo '{"ingestionJob":{"ingestionJobId":"job-1"}}' ;; esac\nexit 0\n`,
      { mode: 0o755 }
    );
  });

  afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

  const run = (...args: string[]) =>
    spawnSync('bash', [script, ...args], {
      cwd: sampleRoot,
      env: { ...process.env, PATH: `${path.join(root, 'bin')}:${process.env.PATH}` },
      encoding: 'utf-8',
    });
  const copies = () =>
    fs.existsSync(calls)
      ? fs
          .readFileSync(calls, 'utf-8')
          .split('\n')
          .filter(l => l.startsWith('s3 cp'))
      : [];

  it('uploads a directory of regular files without following symlinks', () => {
    const docs = path.join(root, 'docs');
    fs.mkdirSync(docs);
    fs.writeFileSync(path.join(docs, 'guide.txt'), 'hello');
    const r = run(docs);
    expect(r.status).toBe(0);
    expect(copies()).toHaveLength(1);
    expect(copies()[0]).toContain('--no-follow-symlinks');
  });

  it('never follows symlinks when uploading the examples', () => {
    expect(run('--examples').status).toBe(0);
    expect(copies()).toHaveLength(1);
    expect(copies()[0]).toContain('--no-follow-symlinks');
  });

  it('refuses a directory that contains a symlink, and uploads nothing', () => {
    const docs = path.join(root, 'docs');
    fs.mkdirSync(docs);
    fs.writeFileSync(path.join(root, 'private.txt'), 'secret');
    fs.symlinkSync(path.join(root, 'private.txt'), path.join(docs, 'guide.txt'));
    const r = run(docs);
    expect(r.status).not.toBe(0);
    expect(r.stdout + r.stderr).toMatch(/symlink/);
    expect(copies()).toEqual([]);
  });

  it('refuses a directory that is itself a symlink', () => {
    const real = path.join(root, 'real');
    fs.mkdirSync(real);
    fs.writeFileSync(path.join(real, 'guide.txt'), 'hello');
    const link = path.join(root, 'link');
    fs.symlinkSync(real, link);
    expect(run(link).status).not.toBe(0);
    expect(copies()).toEqual([]);
  });
});
