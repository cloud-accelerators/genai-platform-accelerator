// Skip Docker bundling in CDK unit tests — assets are empty stubs but
// CloudFormation template structure (what we actually assert on) is unaffected.
process.env.CDK_CONTEXT_JSON = JSON.stringify({ "aws:cdk:bundling-stacks": [] });
