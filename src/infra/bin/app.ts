#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { addAcceleratorStacks } from "../lib/accelerator-app";
import { loadConfig } from "../lib/config";

const app = new cdk.App();
const env = app.node.tryGetContext("env") ?? "dev";
const config = loadConfig(env);

const awsEnv: cdk.Environment = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: config.region ?? process.env.CDK_DEFAULT_REGION ?? "eu-west-1",
};

addAcceleratorStacks(app, config, env, awsEnv);

app.synth();
