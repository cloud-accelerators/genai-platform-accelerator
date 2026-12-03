#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";
import { addAcceleratorStacks } from "../lib/accelerator-app";
import { loadConfig } from "../lib/config";

const app = new cdk.App();
const env = app.node.tryGetContext("env") ?? "dev";
const config = loadConfig(env);

const awsEnv: cdk.Environment = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  // env.<env>.json's region, or your AWS setup's when the file leaves it out
  region: config.region,
};

addAcceleratorStacks(app, config, env, awsEnv);

// cdk-nag's AWS Solutions rules, when the synth asks for them (npm run synth:ci)
if (app.node.tryGetContext("nag") === true) {
  cdk.Validations.of(app).addPlugins(new AwsSolutionsChecks(app));
}

app.synth();
