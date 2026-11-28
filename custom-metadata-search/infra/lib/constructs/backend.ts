import * as cdk from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { BACKEND_SOURCES, webFunctionBundling } from "./bundling";
import { KnowledgeBase } from "./knowledge-base";

export interface BackendProps {
	/** Root of the sample, which holds backend/ and data/questions.json. */
	readonly samplePath: string;
	readonly knowledgeBase: KnowledgeBase;
	/** The user pool whose ID tokens the server accepts. */
	readonly userPoolId: string;
	/**
	 * Name of the Systems Manager parameter that holds the ID of the app
	 * client. The server reads it when it starts. See the stack for why this
	 * isn't an environment variable.
	 */
	readonly clientIdParameterName: string;
}

/** Regions where AWS Lambda Web Functions were available at launch. */
export const WEB_FUNCTION_REGIONS = [
	"us-east-1",
	"us-east-2",
	"us-west-2",
	"ap-northeast-1",
	"eu-west-1",
];

/** Covers a whole agentic retrieval answer, which streams over one request. */
const REQUEST_TIMEOUT = cdk.Duration.minutes(5);

/**
 * The API of the web app: one HTTP server (Hono on Node.js) that runs as an
 * AWS Lambda Web Function.
 *
 * The endpoint uses IAM authorization and has no public access. The only
 * principal allowed to call it is the CloudFront distribution of the web
 * app, which signs each request with origin access control. Lambda doesn't
 * know the web app's users, so the server verifies the Amazon Cognito ID
 * token of every request itself.
 */
export class Backend extends Construct {
	readonly webFunction: lambda.WebFunction;
	readonly role: iam.Role;

	constructor(scope: Construct, id: string, props: BackendProps) {
		super(scope, id);
		const stack = cdk.Stack.of(this);

		if (
			!cdk.Token.isUnresolved(stack.region) &&
			!WEB_FUNCTION_REGIONS.includes(stack.region)
		) {
			cdk.Annotations.of(this).addWarningV2(
				"custom-metadata-search:web-function-region",
				`AWS Lambda Web Functions launched in ${WEB_FUNCTION_REGIONS.join(", ")}. ` +
					`If ${stack.region} doesn't support them yet, deploy with -c deployWebApp=false.`,
			);
		}

		// A web function uses two log groups. Its execution environments write
		// to the one whose name ends in .local, and Lambda copies those events
		// to the other one, which is the one to read. Both belong to the stack:
		// without them, the construct creates the first and Lambda the second,
		// and both stay behind after cdk destroy.
		const logGroup = new logs.LogGroup(this, "Logs", {
			retention: logs.RetentionDays.ONE_MONTH,
			removalPolicy: cdk.RemovalPolicy.DESTROY,
		});
		const localLogGroup = new logs.LogGroup(this, "LocalLogs", {
			logGroupName: `${logGroup.logGroupName}.local`,
			retention: logs.RetentionDays.ONE_MONTH,
			removalPolicy: cdk.RemovalPolicy.DESTROY,
		});

		const { knowledgeBase } = props;
		// The permissions are inline, so they exist before the first revision
		// of the function starts.
		this.role = new iam.Role(this, "ExecutionRole", {
			assumedBy: new iam.ServicePrincipal("lambda.amazonaws.com"),
			description:
				"Execution role of the custom metadata search sample web function",
			inlinePolicies: {
				"web-function": new iam.PolicyDocument({
					statements: [
						// Without all three actions on both log groups, the
						// output of the server is lost.
						new iam.PolicyStatement({
							sid: "WriteLogs",
							actions: [
								"logs:CreateLogGroup",
								"logs:CreateLogStream",
								"logs:PutLogEvents",
							],
							resources: [logGroup.logGroupArn, localLogGroup.logGroupArn],
						}),
						new iam.PolicyStatement({
							sid: "ReadAndSearchKnowledgeBase",
							actions: [
								"bedrock:GetKnowledgeBase",
								"bedrock:ListIngestionJobs",
								"bedrock:Retrieve",
								// Agentic retrieval reads whole documents with the
								// caller's credentials.
								"bedrock:GetDocumentContent",
							],
							resources: [knowledgeBase.knowledgeBaseArn],
						}),
						new iam.PolicyStatement({
							sid: "SetSearchableFields",
							actions: ["bedrock:UpdateKnowledgeBase"],
							resources: [knowledgeBase.knowledgeBaseArn],
						}),
						// UpdateKnowledgeBase takes the service role again, so the
						// caller must be allowed to pass it to Amazon Bedrock.
						new iam.PolicyStatement({
							sid: "PassKnowledgeBaseRole",
							actions: ["iam:PassRole"],
							resources: [knowledgeBase.serviceRole.roleArn],
							conditions: {
								StringEquals: {
									"iam:PassedToService": "bedrock.amazonaws.com",
								},
							},
						}),
						// These two actions don't support resource-level
						// permissions. The retrieval inside agentic retrieval is
						// authorized as bedrock:Retrieve on the knowledge base.
						new iam.PolicyStatement({
							sid: "AgenticRetrieval",
							actions: [
								"bedrock:AgenticRetrieveStream",
								"bedrock:InvokeModelWithResponseStream",
							],
							resources: ["*"],
						}),
						new iam.PolicyStatement({
							sid: "ReadAppClientId",
							actions: ["ssm:GetParameter"],
							resources: [
								stack.formatArn({
									service: "ssm",
									resource: "parameter",
									resourceName: props.clientIdParameterName.replace(/^\//, ""),
								}),
							],
						}),
					],
				}),
			},
		});

		this.webFunction = new lambda.WebFunction(this, "WebFunction", {
			// The name is generated, because a web function name must be unique
			// in the account across Regions.
			revisionDescription: "Custom metadata search sample API",
			code: lambda.WebFunctionCode.fromAssetToManagedBucket(props.samplePath, {
				bundling: webFunctionBundling(props.samplePath),
				exclude: BACKEND_SOURCES,
				ignoreMode: cdk.IgnoreMode.GIT,
				copyOptions: {
					logGroup: new logs.LogGroup(this, "CodeCopyLogs", {
						retention: logs.RetentionDays.ONE_MONTH,
						removalPolicy: cdk.RemovalPolicy.DESTROY,
					}),
				},
			}),
			runtime: lambda.WebFunctionRuntime.NODEJS_24_X,
			// Never APPLICATION_MANAGED here: that makes the endpoint public.
			defaultEndpointAuth: lambda.WebFunctionAuthType.IAM_AUTH,
			defaultEndpoint: {
				endpointDescription: "Custom metadata search sample API",
			},
			role: this.role,
			logGroup,
			timeout: REQUEST_TIMEOUT,
			// IDs only. Anyone who can read a revision can read these values,
			// so they must not hold secrets.
			environment: {
				KNOWLEDGE_BASE_ID: knowledgeBase.knowledgeBaseId,
				DATA_SOURCE_ID: knowledgeBase.dataSourceId,
				USER_POOL_ID: props.userPoolId,
				USER_POOL_CLIENT_ID_PARAMETER: props.clientIdParameterName,
			},
		});
	}

	/** Domain name of the endpoint, which is the origin of the distribution. */
	get domainName(): string {
		return this.webFunction.endpoint.domainName;
	}

	/**
	 * Allow one CloudFront distribution, and nothing else, to call the
	 * endpoint. The statement goes into the resource-based policy of the web
	 * function.
	 */
	allowDistribution(distribution: cloudfront.IDistributionRef): void {
		const { distributionId } = distribution.distributionRef;
		this.webFunction.endpoint.grants.invoke(
			new iam.ServicePrincipal("cloudfront.amazonaws.com", {
				conditions: {
					StringEquals: {
						"aws:SourceArn": cdk.Stack.of(this).formatArn({
							service: "cloudfront",
							region: "",
							resource: "distribution",
							resourceName: distributionId,
						}),
					},
				},
			}),
		);
	}
}
