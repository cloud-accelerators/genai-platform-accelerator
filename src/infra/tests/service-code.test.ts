import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { serviceCode } from '../lib/service-code';
import { TEST_ENV } from './fixtures/stack-builder';

// The S3 object key of an asset is its fingerprint, so equal keys mean CDK
// would not upload new code.
function assetKey(code: lambda.AssetCode): string {
  const stack = new cdk.Stack(new cdk.App(), 'ServiceCodeTest', { env: TEST_ENV });
  return code.bind(stack).s3Location!.objectKey;
}

function write(dir: string, file: string, content: string): void {
  fs.mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
  fs.writeFileSync(path.join(dir, file), content);
}

describe('serviceCode', () => {
  let dir: string;

  beforeEach(() => {
    dir = fs.mkdtempSync(path.join(os.tmpdir(), 'service-code-'));
    write(dir, 'src/handler.py', 'def handler(event, context):\n    return {}\n');
  });

  afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));

  it('ignores tests and Python caches when fingerprinting', () => {
    const before = assetKey(serviceCode(dir));
    write(dir, 'tests/test_handler.py', 'def test_handler():\n    pass\n');
    write(dir, 'src/__pycache__/handler.cpython-313.pyc', 'compiled');
    write(dir, '.pytest_cache/README.md', 'cache');

    expect(assetKey(serviceCode(dir))).toBe(before);
    // Plain fromAsset sees the new files, which is what this helper avoids
    expect(assetKey(lambda.Code.fromAsset(dir))).not.toBe(before);
  });

  it('still picks up source changes', () => {
    const before = assetKey(serviceCode(dir));
    write(dir, 'src/handler.py', 'def handler(event, context):\n    return {"ok": True}\n');

    expect(assetKey(serviceCode(dir))).not.toBe(before);
  });

  it('adds caller excludes to the defaults', () => {
    const before = assetKey(serviceCode(dir, { exclude: ['Dockerfile'] }));
    write(dir, 'Dockerfile', 'FROM scratch\n');
    write(dir, 'tests/test_handler.py', 'def test_handler():\n    pass\n');

    expect(assetKey(serviceCode(dir, { exclude: ['Dockerfile'] }))).toBe(before);
  });
});
