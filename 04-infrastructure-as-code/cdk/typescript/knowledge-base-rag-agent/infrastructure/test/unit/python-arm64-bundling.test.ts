/**
 * LocalPythonArm64Bundling Tests
 *
 * The bundler must install arm64 wheels only, copy the agent code, and fail
 * with an install hint (not fall back to Docker) when uv is missing.
 */

import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

jest.mock('child_process', () => ({ execFileSync: jest.fn() }));
import { execFileSync } from 'child_process';
import {
  AGENTCORE_PYTHON_PLATFORM,
  LocalPythonArm64Bundling,
} from '../../lib/utils/python-arm64-bundling';

const execMock = execFileSync as unknown as jest.Mock;

describe('LocalPythonArm64Bundling', () => {
  let root: string;
  let src: string;
  let out: string;

  beforeEach(() => {
    execMock.mockReset();
    root = fs.mkdtempSync(path.join(os.tmpdir(), 'bundling-test-'));
    src = path.join(root, 'src-dir');
    out = path.join(root, 'out');
    fs.mkdirSync(path.join(src, 'src', '__pycache__'), { recursive: true });
    fs.mkdirSync(out);
    fs.writeFileSync(path.join(src, 'requirements.txt'), 'boto3\n');
    fs.writeFileSync(path.join(src, 'requirements.lock'), 'boto3==1.0 --hash=sha256:00\n');
    fs.writeFileSync(path.join(src, 'main.py'), 'print("hi")\n');
    fs.writeFileSync(path.join(src, 'src', 'agent.py'), '');
    fs.writeFileSync(path.join(src, 'src', '__pycache__', 'agent.cpython-313.pyc'), '');
  });

  afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

  const bundler = () =>
    new LocalPythonArm64Bundling({
      sourceDir: src,
      pythonVersion: '3.13',
      include: ['main.py', 'src'],
    });

  it('installs arm64 wheels only, for the runtime Python version', () => {
    expect(bundler().tryBundle(out)).toBe(true);
    const install = execMock.mock.calls.find(c => c[1][0] === 'pip');
    expect(install).toBeDefined();
    const args: string[] = install[1];
    expect(args).toEqual(
      expect.arrayContaining(['install', '--only-binary=:all:', '--target', out])
    );
    expect(args[args.indexOf('--python-platform') + 1]).toBe(AGENTCORE_PYTHON_PLATFORM);
    expect(AGENTCORE_PYTHON_PLATFORM).toBe('aarch64-manylinux2014');
    expect(args[args.indexOf('--python-version') + 1]).toBe('3.13');
    expect(args[args.indexOf('-r') + 1]).toBe(path.join(src, 'requirements.lock'));
  });

  it('installs only hash-verified, pinned packages from the lock', () => {
    bundler().tryBundle(out);
    const args: string[] = execMock.mock.calls.find(c => c[1][0] === 'pip')[1];
    expect(args).toEqual(expect.arrayContaining(['--require-hashes', '--no-deps']));
  });

  it('fails with a hint when requirements.lock is missing', () => {
    fs.rmSync(path.join(src, 'requirements.lock'));
    expect(() => bundler().tryBundle(out)).toThrow(/lock-agent-requirements\.sh/);
    expect(execMock.mock.calls.some(c => c[1][0] === 'pip')).toBe(false);
  });

  it('copies the agent code into the package root, without bytecode caches', () => {
    bundler().tryBundle(out);
    expect(fs.existsSync(path.join(out, 'main.py'))).toBe(true);
    expect(fs.existsSync(path.join(out, 'src', 'agent.py'))).toBe(true);
    expect(fs.existsSync(path.join(out, 'src', '__pycache__'))).toBe(false);
  });

  it('fails with an install hint when uv is missing', () => {
    execMock.mockImplementation((cmd: string, args: string[]) => {
      if (cmd === 'uv' && args[0] === '--version') throw new Error('ENOENT');
    });
    expect(() => bundler().tryBundle(out)).toThrow(/needs uv on PATH/);
    expect(execMock.mock.calls.some(c => c[1][0] === 'pip')).toBe(false);
  });
});
