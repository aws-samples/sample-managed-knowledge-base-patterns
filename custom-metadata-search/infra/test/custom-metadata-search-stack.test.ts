import * as fs from "node:fs";
import * as path from "node:path";
import * as cdk from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks } from "cdk-nag";
import { REPORTS_PREFIX } from "../lib/constructs/knowledge-base";
import {
	CustomMetadataSearchStack,
	CustomMetadataSearchStackProps,
	DEMO_USERS,
	LOCALHOST_URL,
} from "../lib/custom-metadata-search-stack";

const CDK_JSON_CONTEXT: Record<string, unknown> = JSON.parse(
	fs.readFileSync(path.join(__dirname, "..", "cdk.json"), "utf8"),
).context;

const ACCOUNT = "123456789012";
const REGION = "us-east-1";

/** Resource types that exist only when the web app is deployed. */
const WEB_APP_TYPES = [
	"AWS::CloudFront::Distribution",
	"AWS::CloudFront::OriginAccessControl",
	"AWS::CloudFront::CachePolicy",
	"AWS::Cognito::UserPool",
	"AWS::Cognito::UserPoolClient",
	"AWS::Lambda::WebFunction",
	"AWS::Lambda::WebFunctionRevision",
	"AWS::Lambda::WebFunctionEndpoint",
	"AWS::Lambda::ResourcePolicy",
	"AWS::SecretsManager::Secret",
	"AWS::SSM::Parameter",
];

function createStack(
	overrides: Partial<CustomMetadataSearchStackProps> = {},
	environmentAgnostic = false,
): { app: cdk.App; stack: CustomMetadataSearchStack } {
	// Synthesize with the feature flags of cdk.json, which change rendered
	// values such as ARN partitions. Skip the npm builds of the web app and
	// the web function: the tests check the template, not the bundles.
	const app = new cdk.App({
		context: { ...CDK_JSON_CONTEXT, "aws:cdk:bundling-stacks": [] },
	});
	cdk.Validations.of(app).addPlugins(new AwsSolutionsChecks(app));
	const stack = new CustomMetadataSearchStack(app, "TestStack", {
		env: environmentAgnostic ? undefined : { account: ACCOUNT, region: REGION },
		deployWebApp: true,
		allowLocalhostCallback: false,
		...overrides,
	});
	return { app, stack };
}

function synthesize(
	overrides: Partial<CustomMetadataSearchStackProps> = {},
): Template {
	return Template.fromStack(createStack(overrides).stack);
}

/** Return the only resource of a type, failing if there are none or several. */
function only(template: Template, type: string): { id: string; resource: any } {
	const resources = Object.entries(template.findResources(type));
	expect(resources).toHaveLength(1);
	const [id, resource] = resources[0];
	return { id, resource };
}

/** Return the role with this description, with its logical ID. */
function roleDescribed(
	template: Template,
	description: RegExp,
): { id: string; resource: any } {
	const roles = Object.entries(template.findResources("AWS::IAM::Role")).filter(
		([, role]) => description.test(role.Properties.Description ?? ""),
	);
	expect(roles).toHaveLength(1);
	return { id: roles[0][0], resource: roles[0][1] };
}

/** Return the statements of the inline policies and attached policies of a role. */
function statementsOf(template: Template, roleId: string): any[] {
	const role = template.findResources("AWS::IAM::Role")[roleId];
	const inline = (role.Properties.Policies ?? []).flatMap(
		(policy: any) => policy.PolicyDocument.Statement,
	);
	const attached = Object.values(template.findResources("AWS::IAM::Policy"))
		.filter((policy: any) =>
			policy.Properties.Roles.some((ref: any) => ref.Ref === roleId),
		)
		.flatMap((policy: any) => policy.Properties.PolicyDocument.Statement);
	return [...inline, ...attached];
}

describe("the knowledge base", () => {
	const { app, stack } = createStack();
	const template = Template.fromStack(stack);
	const documents = Object.entries(
		template.findResources("AWS::S3::Bucket"),
	).find(([id]) => id.startsWith("KnowledgeBaseDocumentsBucket"));
	const [bucketId, bucket] = documents as [string, any];

	// An unacknowledged finding makes synth throw.
	test("passes cdk-nag AwsSolutions checks", () => {
		expect(() => app.synth()).not.toThrow();
	});

	test("the bucket blocks public access, turns off ACLs, and encrypts with SSE-S3", () => {
		expect(bucket.Properties).toMatchObject({
			PublicAccessBlockConfiguration: {
				BlockPublicAcls: true,
				BlockPublicPolicy: true,
				IgnorePublicAcls: true,
				RestrictPublicBuckets: true,
			},
			OwnershipControls: {
				Rules: [{ ObjectOwnership: "BucketOwnerEnforced" }],
			},
			BucketEncryption: {
				ServerSideEncryptionConfiguration: [
					{
						BucketKeyEnabled: true,
						ServerSideEncryptionByDefault: { SSEAlgorithm: "AES256" },
					},
				],
			},
		});
	});

	test("every bucket denies requests that don't use TLS", () => {
		const policies = Object.values(
			template.findResources("AWS::S3::BucketPolicy"),
		);
		expect(policies.length).toBe(
			Object.keys(template.findResources("AWS::S3::Bucket")).length,
		);
		for (const policy of policies) {
			expect(policy.Properties.PolicyDocument.Statement).toEqual(
				expect.arrayContaining([
					expect.objectContaining({
						Effect: "Deny",
						Condition: { Bool: { "aws:SecureTransport": "false" } },
					}),
				]),
			);
		}
	});

	test("the reports are uploaded under the data source prefix", () => {
		template.hasResourceProperties("Custom::CDKBucketDeployment", {
			DestinationBucketName: { Ref: bucketId },
			DestinationBucketKeyPrefix: REPORTS_PREFIX,
		});
	});

	test("the service role trusts only Amazon Bedrock knowledge bases of this account", () => {
		const role = roleDescribed(template, /Lets Amazon Bedrock read/);
		expect(role.resource.Properties.AssumeRolePolicyDocument.Statement).toEqual(
			[
				{
					Action: "sts:AssumeRole",
					Effect: "Allow",
					Principal: { Service: "bedrock.amazonaws.com" },
					Condition: {
						StringEquals: { "aws:SourceAccount": ACCOUNT },
						ArnLike: {
							"aws:SourceArn": `arn:aws:bedrock:${REGION}:${ACCOUNT}:knowledge-base/*`,
						},
					},
				},
			],
		);
	});

	test("the service role can only list the bucket and read the reports", () => {
		const role = roleDescribed(template, /Lets Amazon Bedrock read/);
		expect(role.resource.Properties.ManagedPolicyArns).toBeUndefined();
		const account = { StringEquals: { "aws:ResourceAccount": ACCOUNT } };
		expect(statementsOf(template, role.id)).toEqual([
			{
				Sid: "ListBucket",
				Action: "s3:ListBucket",
				Effect: "Allow",
				Resource: { "Fn::GetAtt": [bucketId, "Arn"] },
				Condition: account,
			},
			{
				Sid: "ReadReports",
				Action: "s3:GetObject",
				Effect: "Allow",
				Resource: {
					"Fn::Join": ["", [{ "Fn::GetAtt": [bucketId, "Arn"] }, "/reports/*"]],
				},
				Condition: account,
			},
		]);
	});

	test("the knowledge base is a managed knowledge base with the managed embedding model", () => {
		const knowledgeBase = only(
			template,
			"AWS::Bedrock::KnowledgeBase",
		).resource;
		expect(knowledgeBase.Properties).toMatchObject({
			Name: "teststack-kb",
			KnowledgeBaseConfiguration: {
				Type: "MANAGED",
				ManagedKnowledgeBaseConfiguration: { EmbeddingModelType: "MANAGED" },
			},
			Tags: { project: "custom-metadata-search-sample" },
		});
		// CloudFormation has no property for the searchable fields. They are
		// set after the deploy with UpdateKnowledgeBase.
		expect(JSON.stringify(knowledgeBase.Properties)).not.toMatch(
			/metadataConfigurations/i,
		);
	});

	test("the data source reads only the reports prefix, without document-level access control", () => {
		template.hasResourceProperties("AWS::Bedrock::DataSource", {
			Name: "teststack-s3",
			DataDeletionPolicy: "DELETE",
			DataSourceConfiguration: {
				Type: "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
				ManagedKnowledgeBaseConnectorConfiguration: {
					ConnectorParameters: {
						type: "S3",
						version: "1",
						connectionConfiguration: {
							bucketName: { Ref: bucketId },
							bucketOwnerAccountId: ACCOUNT,
						},
						filterConfiguration: { inclusionPrefixes: [REPORTS_PREFIX] },
						aclEnabled: false,
					},
				},
			},
		});
	});

	test("the data source is created after the role's policy and the reports", () => {
		const dataSource = only(template, "AWS::Bedrock::DataSource").resource;
		const role = roleDescribed(template, /Lets Amazon Bedrock read/);
		const deployment = Object.keys(
			template.findResources("Custom::CDKBucketDeployment", {
				Properties: { DestinationBucketKeyPrefix: REPORTS_PREFIX },
			}),
		);
		const policy = Object.entries(
			template.findResources("AWS::IAM::Policy"),
		).find(([, resource]) =>
			resource.Properties.Roles.some((ref: any) => ref.Ref === role.id),
		);
		expect(dataSource.DependsOn).toEqual(
			expect.arrayContaining([role.id, policy?.[0], ...deployment]),
		);
	});

	test("an ingestion job starts after the data source, with only StartIngestionJob", () => {
		const ingestion = only(template, "Custom::AWS");
		const dataSourceId = only(template, "AWS::Bedrock::DataSource").id;
		expect(ingestion.resource.DependsOn).toContain(dataSourceId);
		expect(JSON.stringify(ingestion.resource.Properties.Create)).toContain(
			'\\"action\\":\\"StartIngestionJob\\"',
		);
		template.hasResourceProperties("AWS::IAM::Policy", {
			PolicyDocument: {
				Statement: [
					{
						Action: "bedrock:StartIngestionJob",
						Effect: "Allow",
						Resource: {
							"Fn::GetAtt": [
								only(template, "AWS::Bedrock::KnowledgeBase").id,
								"KnowledgeBaseArn",
							],
						},
					},
				],
			},
		});
	});

	test("outputs what the Python scripts read", () => {
		for (const output of ["KnowledgeBaseId", "DataSourceId", "BucketName"]) {
			template.hasOutput(output, {});
		}
	});

	// Some accounts cap Lambda memory at 512 MB, and a deploy that asks for
	// more fails.
	test("no Lambda function asks for more than 512 MB of memory", () => {
		for (const fn of Object.values(
			template.findResources("AWS::Lambda::Function"),
		)) {
			expect(fn.Properties.MemorySize ?? 128).toBeLessThanOrEqual(512);
		}
	});
});

describe("the web function", () => {
	const template = synthesize();
	const endpoint = only(template, "AWS::Lambda::WebFunctionEndpoint");
	const distributionId = only(template, "AWS::CloudFront::Distribution").id;

	test("the endpoint uses IAM authorization, so it has no public access", () => {
		expect(endpoint.resource.Properties.AuthType).toBe("IamAuth");
	});

	test("only the distribution of this stack may call the endpoint", () => {
		const policy = only(template, "AWS::Lambda::ResourcePolicy").resource;
		expect(policy.Properties.PolicyDocument.Statement).toEqual([
			expect.objectContaining({
				Effect: "Allow",
				Principal: { Service: "cloudfront.amazonaws.com" },
				Action: "lambda:InvokeWebFunctionEndpoint",
				Resource: { "Fn::GetAtt": [endpoint.id, "EndpointArn"] },
				Condition: {
					StringEquals: {
						"aws:SourceArn": {
							"Fn::Join": [
								"",
								[
									`arn:aws:cloudfront::${ACCOUNT}:distribution/`,
									{ Ref: distributionId },
								],
							],
						},
					},
				},
			}),
		]);
	});

	test("the server runs on Node.js 24 and can stream an answer for five minutes", () => {
		const revision = only(
			template,
			"AWS::Lambda::WebFunctionRevision",
		).resource;
		expect(revision.Properties.BuildConfig.RuntimeConfig.Runtime).toBe(
			"nodejs24.x",
		);
		expect(revision.Properties.ServiceConfig.TimeoutSeconds).toBe(300);
	});

	test("the environment variables hold IDs and a parameter name, not secrets", () => {
		const revision = only(
			template,
			"AWS::Lambda::WebFunctionRevision",
		).resource;
		const environment = revision.Properties.ServiceConfig.EnvironmentVariables;
		expect(Object.keys(environment).sort()).toEqual([
			"DATA_SOURCE_ID",
			"KNOWLEDGE_BASE_ID",
			"USER_POOL_CLIENT_ID_PARAMETER",
			"USER_POOL_ID",
		]);
		expect(environment.USER_POOL_CLIENT_ID_PARAMETER).toBe(
			"/TestStack/web-client-id",
		);
		template.hasResourceProperties("AWS::SSM::Parameter", {
			Name: "/TestStack/web-client-id",
			Type: "String",
			Value: { Ref: only(template, "AWS::Cognito::UserPoolClient").id },
		});
	});

	test("the revision doesn't depend on the app client, which would be a circular dependency", () => {
		const revision = only(
			template,
			"AWS::Lambda::WebFunctionRevision",
		).resource;
		expect(JSON.stringify(revision)).not.toContain(
			only(template, "AWS::Cognito::UserPoolClient").id,
		);
	});

	test("the execution role is limited to this knowledge base, its role, its log group, and its parameter", () => {
		const role = roleDescribed(
			template,
			/Execution role of the custom metadata search/,
		);
		expect(role.resource.Properties.ManagedPolicyArns).toBeUndefined();
		const knowledgeBaseArn = {
			"Fn::GetAtt": [
				only(template, "AWS::Bedrock::KnowledgeBase").id,
				"KnowledgeBaseArn",
			],
		};
		const serviceRole = roleDescribed(template, /Lets Amazon Bedrock read/);
		const statements = statementsOf(template, role.id);
		expect(statements.map((statement) => statement.Sid)).toEqual([
			"WriteLogs",
			"ReadAndSearchKnowledgeBase",
			"SetSearchableFields",
			"PassKnowledgeBaseRole",
			"AgenticRetrieval",
			"ReadAppClientId",
		]);
		const bySid = Object.fromEntries(
			statements.map((statement) => [statement.Sid, statement]),
		);
		// Execution environments write to the .local log group, and Lambda
		// copies the events to the other one. The role needs both.
		const logGroups = template.findResources("AWS::Logs::LogGroup");
		const [logsId] = Object.keys(logGroups).filter((id) =>
			id.startsWith("BackendLogs"),
		);
		const [localLogsId] = Object.keys(logGroups).filter((id) =>
			id.startsWith("BackendLocalLogs"),
		);
		expect(logGroups[localLogsId].Properties.LogGroupName).toEqual({
			"Fn::Join": ["", [{ Ref: logsId }, ".local"]],
		});
		expect(bySid.WriteLogs).toMatchObject({
			Action: [
				"logs:CreateLogGroup",
				"logs:CreateLogStream",
				"logs:PutLogEvents",
			],
			Resource: [
				{ "Fn::GetAtt": [localLogsId, "Arn"] },
				{ "Fn::GetAtt": [logsId, "Arn"] },
			],
		});
		expect(bySid.ReadAndSearchKnowledgeBase).toMatchObject({
			Action: [
				"bedrock:GetDocumentContent",
				"bedrock:GetKnowledgeBase",
				"bedrock:ListIngestionJobs",
				"bedrock:Retrieve",
			],
			Resource: knowledgeBaseArn,
		});
		expect(bySid.SetSearchableFields).toMatchObject({
			Action: "bedrock:UpdateKnowledgeBase",
			Resource: knowledgeBaseArn,
		});
		expect(bySid.PassKnowledgeBaseRole).toMatchObject({
			Action: "iam:PassRole",
			Resource: { "Fn::GetAtt": [serviceRole.id, "Arn"] },
			Condition: {
				StringEquals: { "iam:PassedToService": "bedrock.amazonaws.com" },
			},
		});
		// The only statement on every resource: these two actions don't
		// support resource-level permissions.
		expect(
			statements.filter((statement) => statement.Resource === "*"),
		).toEqual([
			expect.objectContaining({
				Sid: "AgenticRetrieval",
				Action: [
					"bedrock:AgenticRetrieveStream",
					"bedrock:InvokeModelWithResponseStream",
				],
			}),
		]);
		expect(bySid.ReadAppClientId).toMatchObject({
			Action: "ssm:GetParameter",
			Resource: `arn:aws:ssm:${REGION}:${ACCOUNT}:parameter/TestStack/web-client-id`,
		});
	});
});

describe("the distribution", () => {
	const template = synthesize();
	const distribution = only(template, "AWS::CloudFront::Distribution").resource
		.Properties.DistributionConfig;
	const api = distribution.CacheBehaviors[0];
	const apiOrigin = distribution.Origins.find(
		(origin: any) => origin.Id === api.TargetOriginId,
	);

	test("/api/* goes to the endpoint of the web function over HTTPS", () => {
		expect(distribution.CacheBehaviors).toHaveLength(1);
		expect(api.PathPattern).toBe("/api/*");
		expect(api.ViewerProtocolPolicy).toBe("https-only");
		expect(apiOrigin.DomainName).toEqual({
			"Fn::GetAtt": [
				only(template, "AWS::Lambda::WebFunctionEndpoint").id,
				"DomainName",
			],
		});
		expect(apiOrigin.CustomOriginConfig).toMatchObject({
			OriginProtocolPolicy: "https-only",
			OriginSSLProtocols: ["TLSv1.2"],
		});
	});

	test("CloudFront signs API requests and passes the viewer's Authorization header on", () => {
		const accessControl = template.findResources(
			"AWS::CloudFront::OriginAccessControl",
			{
				Properties: {
					OriginAccessControlConfig: {
						OriginAccessControlOriginType: "lambda",
						SigningBehavior: "always-amz-auth",
						SigningProtocol: "sigv4",
					},
				},
			},
		);
		expect(Object.keys(accessControl)).toHaveLength(1);
		expect(apiOrigin.OriginAccessControlId).toEqual({
			"Fn::GetAtt": [Object.keys(accessControl)[0], "Id"],
		});
	});

	test("the Authorization header is in the cache key, and responses live one second at most", () => {
		const cachePolicy = only(template, "AWS::CloudFront::CachePolicy");
		expect(api.CachePolicyId).toEqual({ Ref: cachePolicy.id });
		expect(cachePolicy.resource.Properties.CachePolicyConfig).toMatchObject({
			MinTTL: 0,
			DefaultTTL: 0,
			MaxTTL: 1,
			ParametersInCacheKeyAndForwardedToOrigin: {
				HeadersConfig: {
					HeaderBehavior: "whitelist",
					Headers: ["Authorization"],
				},
				CookiesConfig: { CookieBehavior: "none" },
			},
		});
	});

	test("the API behavior forwards everything except Host, allows every method, and doesn't compress", () => {
		// The managed AllViewerExceptHostHeader origin request policy.
		expect(api.OriginRequestPolicyId).toBe(
			"b689b0a8-53d0-40ab-baf2-68738e2966ac",
		);
		expect(api.AllowedMethods).toEqual(
			expect.arrayContaining(["GET", "PUT", "POST"]),
		);
		expect(api.Compress).toBe(false);
	});

	test("the web app bucket is reachable only through the distribution", () => {
		const defaultOrigin = distribution.Origins.find(
			(origin: any) =>
				origin.Id === distribution.DefaultCacheBehavior.TargetOriginId,
		);
		expect(defaultOrigin.S3OriginConfig).toEqual({ OriginAccessIdentity: "" });
		expect(defaultOrigin.OriginAccessControlId).toBeDefined();
		expect(distribution.DefaultCacheBehavior.ViewerProtocolPolicy).toBe(
			"redirect-to-https",
		);
	});

	test("responses carry a content security policy that allows only the app and Amazon Cognito", () => {
		const headers = only(template, "AWS::CloudFront::ResponseHeadersPolicy")
			.resource.Properties.ResponseHeadersPolicyConfig.SecurityHeadersConfig;
		const policy = JSON.stringify(
			headers.ContentSecurityPolicy.ContentSecurityPolicy,
		);
		expect(policy).toContain("default-src 'self'");
		expect(policy).toContain("frame-ancestors 'none'");
		expect(policy).toContain(`https://cognito-idp.${REGION}.amazonaws.com`);
		expect(policy).not.toContain("lambda-web");
	});
});

describe("the user pool", () => {
	const template = synthesize();

	test("users can't sign themselves up", () => {
		template.hasResourceProperties("AWS::Cognito::UserPool", {
			AdminCreateUserConfig: { AllowAdminCreateUserOnly: true },
		});
	});

	test("the app client is public, uses the authorization code flow, and can't write the department", () => {
		const client = only(template, "AWS::Cognito::UserPoolClient").resource
			.Properties;
		expect(client.GenerateSecret).toBe(false);
		expect(client.AllowedOAuthFlows).toEqual(["code"]);
		expect(client.WriteAttributes).toEqual(["email"]);
		expect(client.ReadAttributes).toBeUndefined();
		expect(client.CallbackURLs).toHaveLength(1);
		expect(JSON.stringify(client.CallbackURLs)).toContain(
			only(template, "AWS::CloudFront::Distribution").id,
		);
	});

	test("one demo user is an administrator, and the other belongs to the Quality department", () => {
		expect(DEMO_USERS).toEqual([
			{ email: "admin@example.com", admin: true },
			{ email: "quality@example.com", department: "Quality" },
		]);
		template.hasResourceProperties("AWS::Cognito::UserPoolUser", {
			Username: "quality@example.com",
			UserAttributes: Match.arrayWith([
				{ Name: "custom:department", Value: "Quality" },
			]),
		});
		const admin = template.findResources("AWS::Cognito::UserPoolUser", {
			Properties: { Username: "admin@example.com" },
		});
		expect(JSON.stringify(admin)).not.toContain("custom:department");
		template.hasResourceProperties(
			"AWS::Cognito::UserPoolUserToGroupAttachment",
			{
				GroupName: "admins",
				Username: "admin@example.com",
			},
		);
		template.resourceCountIs("AWS::Cognito::UserPoolUserToGroupAttachment", 1);
	});

	test("the demo password is generated in Secrets Manager and never appears in the template", () => {
		const secret = only(template, "AWS::SecretsManager::Secret");
		expect(secret.resource.Properties.GenerateSecretString).toBeDefined();
		expect(secret.resource.Properties.SecretString).toBeUndefined();
		const setting = only(template, "Custom::DemoUserPassword").resource
			.Properties;
		expect(Object.keys(setting).sort()).toEqual([
			"SecretArn",
			"ServiceToken",
			"UserPoolId",
			"Usernames",
		]);
		expect(setting.SecretArn).toEqual({ Ref: secret.id });
		expect(JSON.stringify(template.toJSON())).not.toMatch(
			/resolve:secretsmanager/,
		);
	});
});

describe("context values", () => {
	test("deployWebApp=false leaves only what the Python scripts need", () => {
		const { app, stack } = createStack({ deployWebApp: false });
		expect(() => app.synth()).not.toThrow();
		const template = Template.fromStack(stack);
		for (const type of WEB_APP_TYPES) {
			template.resourceCountIs(type, 0);
		}
		template.resourceCountIs("AWS::Bedrock::KnowledgeBase", 1);
		template.resourceCountIs("AWS::S3::Bucket", 1);
		expect(Object.keys(template.toJSON().Outputs).sort()).toEqual([
			"BucketName",
			"DataSourceId",
			"KnowledgeBaseId",
		]);
	});

	test("the web app adds its URL and the ARN of the password secret to the outputs", () => {
		const template = synthesize();
		for (const type of WEB_APP_TYPES) {
			expect(Object.keys(template.findResources(type)).length).toBeGreaterThan(
				0,
			);
		}
		for (const output of [
			"WebAppUrl",
			"DemoUserPasswordSecretArn",
			"UserPoolId",
			"UserPoolClientId",
			"CognitoDomainUrl",
			"ApiEndpointDomainName",
		]) {
			template.hasOutput(output, {});
		}
	});

	test("adding the web app later doesn't replace the knowledge base", () => {
		const logicalIds = (template: Template) =>
			[
				"AWS::Bedrock::KnowledgeBase",
				"AWS::Bedrock::DataSource",
				"AWS::S3::Bucket",
			].map((type) =>
				Object.keys(template.findResources(type)).filter((id) =>
					id.startsWith("KnowledgeBase"),
				),
			);
		expect(logicalIds(synthesize({ deployWebApp: false }))).toEqual(
			logicalIds(synthesize()),
		);
	});

	test("allowLocalhostCallback adds the Vite dev server as a callback URL", () => {
		const client = only(
			synthesize({ allowLocalhostCallback: true }),
			"AWS::Cognito::UserPoolClient",
		).resource.Properties;
		expect(client.CallbackURLs).toContain(LOCALHOST_URL);
		expect(client.LogoutURLs).toContain(LOCALHOST_URL);
	});

	test("a Region without Lambda Web Functions at launch gets a warning, not an error", () => {
		const app = new cdk.App({
			context: { ...CDK_JSON_CONTEXT, "aws:cdk:bundling-stacks": [] },
		});
		const stack = new CustomMetadataSearchStack(app, "TestStack", {
			env: { account: ACCOUNT, region: "eu-central-1" },
			deployWebApp: true,
			allowLocalhostCallback: false,
		});
		const warnings = app
			.synth()
			.getStackByName(stack.stackName)
			.messages.filter((message) => message.level === "warning")
			.map((message) => String(message.entry.data));
		expect(warnings.join("\n")).toMatch(/deployWebApp=false/);
	});
});

describe("deployment without an account or Region", () => {
	// CI synthesizes without AWS credentials, so ARNs hold pseudo parameters
	// such as <AWS::AccountId>, and the acknowledgements must still match.
	test.each([
		true,
		false,
	])("passes cdk-nag AwsSolutions checks with deployWebApp=%p", (deployWebApp) => {
		const { app } = createStack({ deployWebApp }, true);
		expect(() => app.synth()).not.toThrow();
	});
});

describe("clean up", () => {
	const template = synthesize();

	test("every bucket and its objects are deleted with the stack", () => {
		const buckets = Object.values(template.findResources("AWS::S3::Bucket"));
		expect(buckets).toHaveLength(3);
		for (const bucket of buckets) {
			expect(bucket.DeletionPolicy).toBe("Delete");
		}
		template.resourceCountIs("Custom::S3AutoDeleteObjects", 3);
	});

	test("no resource is retained when the stack is deleted", () => {
		for (const resource of Object.values(
			template.toJSON().Resources,
		) as any[]) {
			expect(resource.DeletionPolicy ?? "Delete").toBe("Delete");
		}
	});
});

describe("log groups", () => {
	const template = synthesize();
	const logGroups = template.findResources("AWS::Logs::LogGroup");

	test("every log group is deleted with the stack and keeps events for 30 days", () => {
		expect(Object.keys(logGroups).length).toBeGreaterThan(0);
		for (const logGroup of Object.values(logGroups)) {
			expect(logGroup.DeletionPolicy).toBe("Delete");
			expect(logGroup.Properties.RetentionInDays).toBe(30);
		}
	});

	test("every Lambda function and the web function log to a log group of the stack", () => {
		const functions = template.findResources("AWS::Lambda::Function");
		expect(Object.keys(functions).length).toBeGreaterThan(0);
		for (const fn of Object.values(functions)) {
			expect(Object.keys(logGroups)).toContain(
				fn.Properties.LoggingConfig?.LogGroup?.Ref,
			);
		}
		const revision = only(
			template,
			"AWS::Lambda::WebFunctionRevision",
		).resource;
		expect(Object.keys(logGroups)).toContain(
			revision.Properties.ServiceConfig.TelemetryConfig.LoggingConfig.LogGroup
				.Ref,
		);
	});

	test("log groups are deleted after every role, so no function can recreate them", () => {
		for (const role of Object.values(
			template.findResources("AWS::IAM::Role"),
		)) {
			expect(role.DependsOn).toEqual(
				expect.arrayContaining(Object.keys(logGroups)),
			);
		}
	});
});
