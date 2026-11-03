import * as lambda from "aws-cdk-lib/aws-lambda";
import * as s3assets from "aws-cdk-lib/aws-s3-assets";

/**
 * Files in a service folder that aren't part of the deployed function: tests
 * and the caches Python, pytest and macOS write next to the code.
 *
 * CDK fingerprints every file in an asset folder, so without these a local
 * test run changes the fingerprint and the next deploy uploads new code (or
 * replaces the shared utils layer) although the source hasn't changed. They
 * would also be shipped inside the function package.
 */
export const SERVICE_ASSET_EXCLUDE = [
  "tests",
  "**/__pycache__",
  "**/*.pyc",
  ".pytest_cache",
  "**/.DS_Store",
];

/**
 * Lambda code from a service folder under `src/services`, leaving out
 * {@link SERVICE_ASSET_EXCLUDE}. Use this instead of `lambda.Code.fromAsset`
 * for every function and layer; any `exclude` in `options` is added to the list.
 */
export function serviceCode(path: string, options: s3assets.AssetOptions = {}): lambda.AssetCode {
  return lambda.Code.fromAsset(path, {
    ...options,
    exclude: [...SERVICE_ASSET_EXCLUDE, ...(options.exclude ?? [])],
  });
}
