import * as cdk from 'aws-cdk-lib';
import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';

/**
 * Properties for bundling a Python agent for AgentCore direct code deployment
 */
export interface PythonArm64BundlingProps {
  /** Directory that holds requirements.txt and the agent code */
  readonly sourceDir: string;
  /** Python version of the AgentCore runtime, for example '3.13' */
  readonly pythonVersion: string;
  /** Files and folders under sourceDir to copy into the package root */
  readonly include: string[];
}

/** The platform AgentCore Runtime runs direct code deployments on by default */
export const AGENTCORE_PYTHON_PLATFORM = 'aarch64-manylinux2014';

/**
 * Builds the deployment package on the host, without Docker.
 *
 * AgentCore Runtime runs on Linux arm64. `uv pip install --python-platform`
 * downloads prebuilt arm64 wheels, so an x86 laptop or Cloud Desktop can build
 * the package without emulation. `--only-binary=:all:` makes a dependency
 * that has no arm64 wheel fail here, at synth, instead of at runtime.
 *
 * See https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started-code-deploy-python.html
 */
export class LocalPythonArm64Bundling implements cdk.ILocalBundling {
  constructor(private readonly props: PythonArm64BundlingProps) {}

  tryBundle(outputDir: string): boolean {
    try {
      execFileSync('uv', ['--version'], { stdio: 'ignore' });
    } catch {
      // Fail instead of falling back to Docker: the agent package is built with uv.
      throw new Error(
        'Bundling the AgentCore agent needs uv on PATH. Install it: ' +
          'https://docs.astral.sh/uv/getting-started/installation/'
      );
    }

    execFileSync(
      'uv',
      [
        'pip',
        'install',
        '--python-platform',
        AGENTCORE_PYTHON_PLATFORM,
        '--python-version',
        this.props.pythonVersion,
        '--only-binary=:all:',
        '--target',
        outputDir,
        '--quiet',
        '-r',
        path.join(this.props.sourceDir, 'requirements.txt'),
      ],
      { stdio: ['ignore', 'inherit', 'inherit'] }
    );

    for (const entry of this.props.include) {
      fs.cpSync(path.join(this.props.sourceDir, entry), path.join(outputDir, entry), {
        recursive: true,
        filter: src => !src.split(path.sep).includes('__pycache__'),
      });
    }
    return true;
  }
}

/**
 * Bundling options for a Python agent asset. Local bundling with uv always
 * runs; the image is required by the CDK type but is never used, because
 * tryBundle either succeeds or throws.
 */
export function pythonArm64Bundling(props: PythonArm64BundlingProps): cdk.BundlingOptions {
  return {
    image: cdk.DockerImage.fromRegistry('public.ecr.aws/docker/library/python:3.13-slim'),
    local: new LocalPythonArm64Bundling(props),
  };
}
