import { modelRegionMismatch } from '../../lib/utils/model-region';

describe('modelRegionMismatch', () => {
  it.each([
    ['us.anthropic.claude-sonnet-5-5', 'us-east-1'],
    ['us.anthropic.claude-sonnet-5-5', 'us-west-2'],
    ['eu.anthropic.claude-sonnet-5-5', 'eu-central-1'],
    ['apac.anthropic.claude-sonnet-5-5', 'ap-southeast-2'],
    ['global.anthropic.claude-sonnet-5-5', 'eu-west-1'],
    ['anthropic.claude-sonnet-5-5', 'eu-west-1'],
  ])('allows %s from %s', (model, region) => {
    expect(modelRegionMismatch(model, region)).toBeUndefined();
  });

  it.each([
    ['us.anthropic.claude-sonnet-5-5', 'eu-west-1'],
    ['us.anthropic.claude-sonnet-5-5', 'us-gov-west-1'],
    ['eu.anthropic.claude-sonnet-5-5', 'us-east-1'],
    ['apac.anthropic.claude-sonnet-5-5', 'eu-west-1'],
  ])('refuses %s from %s', (model, region) => {
    expect(modelRegionMismatch(model, region)).toContain(region);
  });
});
