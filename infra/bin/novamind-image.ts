#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { NovaMindImageStack } from "../lib/novamind-image-stack";
import { dev } from "../config/environments";

const app = new cdk.App();
const account = app.node.tryGetContext("account") || process.env.CDK_DEFAULT_ACCOUNT;
if (!account) throw new Error("CDK account binding is required");
new NovaMindImageStack(app, "NovaMindImageDev", {
  env: { account, region: dev.region },
  target: dev,
});
