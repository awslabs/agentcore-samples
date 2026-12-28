/**
 * test-agent.sh runs the agent tests with packages checked against the
 * locks' hashes, as the CDK bundler installs them, so a substituted package
 * fails the install instead of running with the developer's credentials.
 */

import { spawnSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

const sampleRoot = path.join(__dirname, '..', '..', '..', '..');
const script = path.join(sampleRoot, 'scripts', 'test-agent.sh');

describe('test-agent.sh', () => {
  let root: string;
  let calls: string;

  beforeEach(() => {
    root = fs.mkdtempSync(path.join(os.tmpdir(), 'test-agent-test-'));
    calls = path.join(root, 'calls.log');
    // A fake uv that records each call; `uv venv DIR` makes a fake python
    // in DIR that records how pytest is run
    const bin = path.join(root, 'bin');
    fs.mkdirSync(bin);
    fs.writeFileSync(
      path.join(bin, 'uv'),
      [
        '#!/bin/sh',
        'echo "uv $*" >> "$CALLS"',
        'if [ "$1" = venv ]; then',
        '  for a; do d=$a; done',
        '  mkdir -p "$d/bin"',
        `  printf '#!/bin/sh\\necho "python $*" >> "$CALLS"\\n' > "$d/bin/python"`,
        '  chmod +x "$d/bin/python"',
        'fi',
        'exit 0',
        '',
      ].join('\n'),
      { mode: 0o755 }
    );
  });

  afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

  const run = () => {
    const r = spawnSync('bash', [script, '-k', 'lock'], {
      cwd: sampleRoot,
      env: { ...process.env, CALLS: calls, PATH: `${path.join(root, 'bin')}:${process.env.PATH}` },
      encoding: 'utf-8',
    });
    const log = fs.existsSync(calls) ? fs.readFileSync(calls, 'utf-8').trim().split('\n') : [];
    return { status: r.status, log };
  };

  it('installs both locks with hashes required and wheels only', () => {
    const { status, log } = run();
    expect(status).toBe(0);
    const installs = log.filter(l => l.startsWith('uv pip install'));
    expect(installs).toHaveLength(1);
    const args = installs[0].split(' ');
    expect(args).toContain('--require-hashes');
    expect(args[args.indexOf('--only-binary') + 1]).toBe(':all:');
    expect(args.filter((a, i) => args[i - 1] === '-r')).toEqual([
      'requirements.lock',
      'requirements-test.lock',
    ]);
  });

  it('runs pytest from that environment, passing extra arguments on', () => {
    const { log } = run();
    expect(log.filter(l => l.startsWith('python '))).toEqual([
      'python -m pytest -q -p no:cacheprovider tests -k lock',
    ]);
  });

  it('installs nothing outside the locks', () => {
    const { log } = run();
    expect(log.filter(l => /^uv run\b| --with\b/.test(l))).toEqual([]);
  });
});
