#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";
import { CustomMetadataSearchStack } from "../lib/custom-metadata-search-stack";

const app = new cdk.App();

/** Read a boolean context value that may come from `-c key=true`. */
function booleanContext(key: string): boolean {
	const value: unknown = app.node.tryGetContext(key);
	return value === true || value === "true";
}

new CustomMetadataSearchStack(app, "custom-metadata-search", {
	description:
		"Searchable metadata fields in Amazon Bedrock Managed Knowledge Base (sample)",
	env: {
		account: process.env.CDK_DEFAULT_ACCOUNT,
		region: process.env.CDK_DEFAULT_REGION,
	},
	deployWebApp: booleanContext("deployWebApp"),
	allowLocalhostCallback: booleanContext("allowLocalhostCallback"),
});

cdk.Validations.of(app).addPlugins(new AwsSolutionsChecks(app, { verbose: true }));
