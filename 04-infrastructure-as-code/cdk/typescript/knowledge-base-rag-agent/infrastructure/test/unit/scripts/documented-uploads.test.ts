/**
 * Every recursive S3 upload the docs and scripts give must leave symlinks
 * alone: what is uploaded is searchable by every signed-in user, and the AWS
 * CLI follows symlinks unless told not to.
 */

import * as fs from 'fs';
import * as path from 'path';

const sampleRoot = path.join(__dirname, '..', '..', '..', '..');
const SKIP = new Set(['node_modules', 'cdk.out', '.git', 'build', 'dist', 'coverage']);

function files(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap(e => {
    if (SKIP.has(e.name)) return [];
    const p = path.join(dir, e.name);
    if (e.isDirectory()) return files(p);
    return /\.(md|sh)$/.test(e.name) ? [p] : [];
  });
}

// One entry per shell command, with backslash continuations joined
const uploads = files(sampleRoot).flatMap(f =>
  fs
    .readFileSync(f, 'utf-8')
    .replace(/\\\n/g, ' ')
    .split('\n')
    .filter(l => /\baws s3 sync\b/.test(l) || (/\baws s3 cp\b/.test(l) && /--recursive\b/.test(l)))
    .map(l => `${path.relative(sampleRoot, f)}: ${l.trim()}`)
);

describe('documented S3 uploads', () => {
  it('finds the README, docs and script uploads (control)', () => {
    expect(uploads.length).toBeGreaterThanOrEqual(6);
    expect(uploads.some(u => u.startsWith('README.md:'))).toBe(true);
    expect(uploads.some(u => u.startsWith(path.join('scripts', 'upload-documents.sh')))).toBe(true);
  });

  it('never follow symlinks', () => {
    expect(uploads.filter(u => !u.includes('--no-follow-symlinks'))).toEqual([]);
  });
});
