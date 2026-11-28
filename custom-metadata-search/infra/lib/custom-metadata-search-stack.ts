import * as path from "node:path";
import * as cdk from "aws-cdk-lib";
import * as ssm from "aws-cdk-lib/aws-ssm";
import { Construct } from "constructs";
import { Backend } from "./constructs/backend";
import { FrontendHosting } from "./constructs/frontend-hosting";
import { DemoUser, Identity } from "./constructs/identity";
import { KnowledgeBase } from "./constructs/knowledge-base";
import {
	addAutoDeleteObjectsLogGroup,
	deleteLogGroupsAfterRoles,
} from "./log-groups";
import { addNagSuppressions } from "./nag-suppressions";

export interface CustomMetadataSearchStackProps extends cdk.StackProps {
	/**
	 * Deploy the web app (CloudFront, Amazon Cognito, and a Lambda Web
	 * Function) next to the knowledge base. Without it, the stack holds only
	 * what the Python scripts need.
	 */
	readonly deployWebApp: boolean;
	/** Allow http://localhost:5173 as a Cognito callback for local development. */
	readonly allowLocalhostCallback: boolean;
}

/**
 * The users of the web app. The administrator searches every report and can
 * change the searchable fields. The quality team member searches only the
 * reports of the Quality department.
 */
export const DEMO_USERS: DemoUser[] = [
	{ email: "admin@example.com", admin: true },
	{ email: "quality@example.com", department: "Quality" },
];
export const LOCALHOST_URL = "http://localhost:5173";

const SAMPLE_ROOT = path.join(__dirname, "..", "..");

/**
 * AnyCompany's monthly service reports in a Managed Knowledge Base, with
 * their metadata attributes, and optionally a web app to search them.
 *
 * | Part           | Resources                                            |
 * | -------------- | ---------------------------------------------------- |
 * | Knowledge base | S3 bucket, IAM role, knowledge base, S3 data source  |
 * | Web app        | CloudFront, S3, Amazon Cognito, Lambda Web Function  |
 */
export class CustomMetadataSearchStack extends cdk.Stack {
	constructor(
		scope: Construct,
		id: string,
		props: CustomMetadataSearchStackProps,
	) {
		super(scope, id, props);
		cdk.Tags.of(this).add("project", "custom-metadata-search-sample");

		// Knowledge base names allow letters, numbers, and single hyphens or
		// underscores, which every stack name satisfies except for "--".
		const name = this.stackName.toLowerCase().replace(/-+/g, "-");

		const knowledgeBase = new KnowledgeBase(this, "KnowledgeBase", {
			name,
			reportsPath: path.join(SAMPLE_ROOT, "data", "reports"),
		});

		const outputs: Record<string, string> = {
			KnowledgeBaseId: knowledgeBase.knowledgeBaseId,
			DataSourceId: knowledgeBase.dataSourceId,
			BucketName: knowledgeBase.bucket.bucketName,
		};

		let webApp: WebApp | undefined;
		if (props.deployWebApp) {
			webApp = this.addWebApp(knowledgeBase, props.allowLocalhostCallback);
			Object.assign(outputs, webApp.outputs);
		}

		for (const [outputName, value] of Object.entries(outputs)) {
			new cdk.CfnOutput(this, outputName, { value });
		}

		addAutoDeleteObjectsLogGroup(this);
		deleteLogGroupsAfterRoles(this);
		addNagSuppressions(this, { knowledgeBase, ...webApp });
	}

	private addWebApp(
		knowledgeBase: KnowledgeBase,
		allowLocalhostCallback: boolean,
	): WebApp {
		// Cognito domain prefixes are global per Region, so add a suffix that is
		// unique to this stack. Reserved words such as "aws" are not allowed.
		const stackSuffix = cdk.Fn.select(
			0,
			cdk.Fn.split("-", cdk.Fn.select(2, cdk.Fn.split("/", this.stackId))),
		);
		const cognitoDomainPrefix = `metadata-search-${stackSuffix}`;
		const cognitoDomainUrl = `https://${cognitoDomainPrefix}.auth.${this.region}.amazoncognito.com`;

		const identity = new Identity(this, "Identity", {
			domainPrefix: cognitoDomainPrefix,
			demoUsers: DEMO_USERS,
		});

		// The server must know the ID of the app client to check the audience
		// of each ID token, but the ID can't be an environment variable of the
		// web function. The app client needs the URL of the distribution (its
		// callback URL), the distribution needs the endpoint of the web
		// function (its origin), and the endpoint needs the function's
		// revision, which holds the environment variables. So the stack writes
		// the ID to a parameter with a fixed name, and the server reads it
		// when it starts.
		const clientIdParameterName = `/${this.stackName}/web-client-id`;

		const backend = new Backend(this, "Backend", {
			samplePath: SAMPLE_ROOT,
			knowledgeBase,
			userPoolId: identity.userPool.userPoolId,
			clientIdParameterName,
		});

		const hosting = new FrontendHosting(this, "Frontend", {
			apiDomainName: backend.domainName,
			connectSources: [
				cognitoDomainUrl,
				`https://cognito-idp.${this.region}.amazonaws.com`,
			],
		});
		backend.allowDistribution(hosting.distribution);

		const webClient = identity.addWebClient([
			hosting.url,
			...(allowLocalhostCallback ? [LOCALHOST_URL] : []),
		]);
		new ssm.StringParameter(this, "WebClientIdParameter", {
			parameterName: clientIdParameterName,
			description:
				"App client ID of the custom metadata search sample web app. Not a secret.",
			stringValue: webClient.userPoolClientId,
		});

		hosting.deploy(path.join(SAMPLE_ROOT, "frontend"), {
			region: this.region,
			userPoolId: identity.userPool.userPoolId,
			userPoolClientId: webClient.userPoolClientId,
			cognitoDomain: cognitoDomainUrl,
		});

		return {
			identity,
			backend,
			hosting,
			outputs: {
				WebAppUrl: hosting.url,
				DemoUserPasswordSecretArn: identity.demoUserPassword.secretArn,
				UserPoolId: identity.userPool.userPoolId,
				UserPoolClientId: webClient.userPoolClientId,
				CognitoDomainUrl: cognitoDomainUrl,
				ApiEndpointDomainName: backend.domainName,
			},
		};
	}
}

/** The constructs of the web app and the stack outputs that describe it. */
interface WebApp {
	readonly identity: Identity;
	readonly backend: Backend;
	readonly hosting: FrontendHosting;
	readonly outputs: Record<string, string>;
}
