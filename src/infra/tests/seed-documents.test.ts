import * as cdk from 'aws-cdk-lib';
import * as fs from 'fs';
import * as path from 'path';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Template } from 'aws-cdk-lib/assertions';
import { SeedDocuments } from '../lib/constructs';
import { TEST_ENV } from './fixtures/stack-builder';

const SAMPLE_DOCUMENTS = '../../docs/examples/sample-documents';

function build(files?: string[]) {
  const app = new cdk.App();
  const stack = new cdk.Stack(app, 'SeedTest', { env: TEST_ENV });
  const knowledgeBucket = new s3.Bucket(stack, 'Knowledge');
  new SeedDocuments(stack, 'Hr', { knowledgeBucket, useCaseId: 'hr-test', path: SAMPLE_DOCUMENTS, files });
  new SeedDocuments(stack, 'It', { knowledgeBucket, useCaseId: 'it-test', path: SAMPLE_DOCUMENTS, files });
  return { app, template: Template.fromStack(stack) };
}

// The files staged for one upload, from the asset its custom resource names
function stagedFiles(app: cdk.App, template: Template, prefix: string): string[] {
  const upload = Object.values(template.findResources('Custom::CDKBucketDeployment'))
    .find((r: any) => r.Properties.DestinationBucketKeyPrefix === prefix) as any;
  const hash = String(upload.Properties.SourceObjectKeys[0]).replace(/\.zip$/, '');
  return fs.readdirSync(path.join(app.synth().directory, `asset.${hash}`)).sort();
}

describe('SeedDocuments', () => {
  it('uploads to the use case\'s folder, never deleting other files there, and keeps them when the stack is deleted', () => {
    const { template } = build(['hr-policy.txt']);
    for (const prefix of ['documents/hr-test/', 'documents/it-test/']) {
      template.hasResourceProperties('Custom::CDKBucketDeployment', {
        DestinationBucketKeyPrefix: prefix,
        Prune: false,
        RetainOnDelete: true,
      });
    }
  });

  it('packages only the files named', () => {
    const { app, template } = build(['hr-policy.txt']);
    expect(stagedFiles(app, template, 'documents/hr-test/')).toEqual(['hr-policy.txt']);
  });

  it('packages every file in the folder when none are named', () => {
    const { app, template } = build();
    expect(stagedFiles(app, template, 'documents/hr-test/'))
      .toEqual(fs.readdirSync(SAMPLE_DOCUMENTS).sort());
  });

  it('shares one log group, kept for a year, across a stack\'s uploads', () => {
    const { template } = build(['hr-policy.txt']);
    template.resourceCountIs('AWS::Logs::LogGroup', 1);
    template.hasResourceProperties('AWS::Logs::LogGroup', { RetentionInDays: 365 });
  });
});
