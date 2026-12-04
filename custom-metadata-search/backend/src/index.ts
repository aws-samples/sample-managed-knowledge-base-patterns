import { BedrockAgentClient } from "@aws-sdk/client-bedrock-agent";
import { BedrockAgentRuntimeClient } from "@aws-sdk/client-bedrock-agent-runtime";
import { GetParameterCommand, SSMClient } from "@aws-sdk/client-ssm";
import { serve } from "@hono/node-server";
import questionSet from "../../data/questions.json" with { type: "json" };
import { createApp } from "./app.ts";
import { cognitoVerifier, type TokenVerifier } from "./auth.ts";
import { BedrockKnowledgeBase } from "./knowledge-base.ts";
import type { Question } from "./types.ts";

// The entry point of the Lambda Web Function: an ordinary HTTP server.
// Lambda starts this file and sends each request to the address in
// AWS_LAMBDA_HTTP_ENDPOINT. Without the variable, as on your computer, the
// server listens on localhost:3000.

/** Read a required environment variable, or stop the server. */
function required(name: string): string {
	const value = process.env[name];
	if (!value) {
		throw new Error(`Set the ${name} environment variable.`);
	}
	return value;
}

const knowledgeBaseId = required("KNOWLEDGE_BASE_ID");
const dataSourceId = required("DATA_SOURCE_ID");
const userPoolId = required("USER_POOL_ID");

// Module-level values are shared by every request of this execution
// environment, so they hold only configuration and SDK clients. Nothing
// about a user is kept here.
const knowledgeBase = new BedrockKnowledgeBase({
	agent: new BedrockAgentClient(),
	runtime: new BedrockAgentRuntimeClient(),
	knowledgeBaseId,
	dataSourceId,
});

/**
 * Return the ID of the app client, which is the audience of the ID tokens.
 * The stack stores it in a Systems Manager parameter, because it can't be an
 * environment variable (see infra/lib/custom-metadata-search-stack.ts). For
 * local development, set USER_POOL_CLIENT_ID instead.
 */
async function appClientId(): Promise<string> {
	if (process.env.USER_POOL_CLIENT_ID) {
		return process.env.USER_POOL_CLIENT_ID;
	}
	const { Parameter } = await new SSMClient().send(
		new GetParameterCommand({
			Name: required("USER_POOL_CLIENT_ID_PARAMETER"),
		}),
	);
	if (!Parameter?.Value) {
		throw new Error("The app client ID parameter has no value.");
	}
	return Parameter.Value;
}

let verifier: Promise<TokenVerifier> | undefined;

/** Create the verifier once. A failed attempt is tried again on the next request. */
function getVerifier(): Promise<TokenVerifier> {
	verifier ??= appClientId()
		.then((clientId) => cognitoVerifier(userPoolId, clientId))
		.catch((error: unknown) => {
			verifier = undefined;
			throw error;
		});
	return verifier;
}

const app = createApp({
	knowledgeBase,
	verifier: getVerifier,
	questions: questionSet.questions as Question[],
});

const [hostname, port] = (
	process.env.AWS_LAMBDA_HTTP_ENDPOINT ?? "localhost:3000"
).split(":");

serve({ fetch: app.fetch, hostname, port: Number(port) }, (address) => {
	console.log(`Listening on ${address.address}:${address.port}`);
});
