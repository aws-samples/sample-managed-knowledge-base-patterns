import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { rules } from "cdk-nag";
import { IConstruct } from "constructs";
import { Backend } from "./constructs/backend";
import { FrontendHosting } from "./constructs/frontend-hosting";
import { Identity } from "./constructs/identity";
import { KnowledgeBase } from "./constructs/knowledge-base";

/** The constructs of the stack. The web app is there only with deployWebApp. */
export interface NagScope {
	readonly knowledgeBase: KnowledgeBase;
	readonly identity?: Identity;
	readonly backend?: Backend;
	readonly hosting?: FrontendHosting;
}

function acknowledge(scope: IConstruct, id: string, reason: string): void {
	cdk.Validations.of(scope).acknowledge({ id, reason });
}

/** A wildcard permission that is accepted, with the reason it is needed. */
interface AcceptedWildcard {
	/**
	 * The AwsSolutions-IAM5 finding, such as `Action::s3:List*`. Regular
	 * expressions match ARNs that contain the account, Region, or a logical ID.
	 */
	readonly finding: string | RegExp;
	readonly reason: string;
}

/**
 * Actions that are accepted on every resource (`"Resource": "*"`). One
 * `Resource::*` finding covers all such statements of a policy, so the
 * actions are checked statement by statement instead.
 */
interface AcceptedAnyResource {
	readonly actions: string[];
	readonly reason: string;
}

interface AcceptedWildcards {
	readonly wildcards?: AcceptedWildcard[];
	readonly anyResource?: AcceptedAnyResource;
}

interface PolicyStatementJson {
	readonly Action?: string | string[];
	readonly Resource?: unknown;
}

/** Return the resolved statements of an IAM policy or of a role's inline policies. */
function statementsOf(
	node: iam.CfnPolicy | iam.CfnRole,
): PolicyStatementJson[] {
	const stack = cdk.Stack.of(node);
	const documents: { Statement?: PolicyStatementJson[] }[] =
		node instanceof iam.CfnPolicy
			? [stack.resolve(node.policyDocument)]
			: (
					(stack.resolve(node.policies) ?? []) as { policyDocument: object }[]
				).map((policy) => stack.resolve(policy.policyDocument));
	return documents.flatMap((document) => document.Statement ?? []);
}

/** Return the actions that a policy grants on every resource. */
function actionsOnAnyResource(node: iam.CfnPolicy | iam.CfnRole): string[] {
	return statementsOf(node)
		.filter((statement) =>
			([] as unknown[]).concat(statement.Resource).includes("*"),
		)
		.flatMap((statement) => ([] as string[]).concat(statement.Action ?? []));
}

/**
 * Acknowledge the AwsSolutions-IAM5 findings (one per wildcard action or
 * resource) of the IAM policies under a scope that match an accepted
 * wildcard. Any other finding stays unacknowledged and fails synthesis, so a
 * wildcard added later is reported instead of waived.
 */
class AcknowledgeWildcardPermissions implements cdk.IAspect {
	constructor(private readonly accepted: AcceptedWildcards) {}

	visit(node: IConstruct): void {
		if (!(node instanceof iam.CfnPolicy || node instanceof iam.CfnRole)) {
			return;
		}
		const findings = rules.iam.IAMNoWildcardPermissions(node);
		if (!Array.isArray(findings)) {
			return;
		}
		for (const finding of findings) {
			const reason = this.reasonFor(node, finding);
			if (reason) {
				acknowledge(node, `AwsSolutions-IAM5[${finding}]`, reason);
			}
		}
	}

	private reasonFor(
		node: iam.CfnPolicy | iam.CfnRole,
		finding: string,
	): string | undefined {
		if (finding === "Resource::*") {
			const anyResource = this.accepted.anyResource;
			const accepted = anyResource?.actions ?? [];
			const granted = actionsOnAnyResource(node);
			return granted.every((action) => accepted.includes(action))
				? anyResource?.reason
				: undefined;
		}
		return this.accepted.wildcards?.find(({ finding: pattern }) =>
			typeof pattern === "string" ? pattern === finding : pattern.test(finding),
		)?.reason;
	}
}

function acknowledgeWildcards(
	scope: IConstruct,
	accepted: AcceptedWildcards,
): void {
	cdk.Aspects.of(scope).add(new AcknowledgeWildcardPermissions(accepted), {
		priority: cdk.AspectPriority.READONLY,
	});
}

/**
 * The CDK asset bucket, such as `cdk-hnb659fds-assets-<account>-<region>`.
 * Without an account at synth time, as in CI, the account is the
 * `<AWS::AccountId>` pseudo parameter, and the partition and Region can be
 * pseudo parameters too, so match any characters but `/`.
 */
const CDK_ASSETS_BUCKET =
	"arn:(?:[^:]+|<AWS::Partition>):s3:::cdk-[a-z0-9]+-assets-[^/]+";
const CDK_ASSETS_OBJECTS = new RegExp(`^Resource::${CDK_ASSETS_BUCKET}/\\*$`);

/**
 * Acknowledge the cdk-nag findings that are accepted for this sample. Each
 * reason states what to change before using the code in production.
 */
export function addNagSuppressions(stack: cdk.Stack, scope: NagScope): void {
	acknowledge(
		stack,
		"AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]",
		"Lambda functions use the AWS managed policy that only grants writing their own CloudWatch logs.",
	);

	const buckets = [
		"KnowledgeBaseDocumentsBucket",
		...(scope.hosting ? ["FrontendBucket"] : []),
	];
	// CDK provider functions created as children of the stack. The ID of
	// the BucketDeployment provider includes its memory size.
	for (const child of stack.node.children) {
		const id = child.node.id;
		if (id.startsWith("Custom::CDKBucketDeployment")) {
			const copyReason =
				"The CDK BucketDeployment handler copies objects from the asset bucket to the buckets of the stack.";
			acknowledgeWildcards(child, {
				wildcards: [
					{
						finding:
							/^Action::s3:(GetObject|GetBucket|List|DeleteObject|Abort)\*$/,
						reason: copyReason,
					},
					{ finding: CDK_ASSETS_OBJECTS, reason: copyReason },
					{
						finding: new RegExp(
							`^Resource::<(${buckets.join("|")})[0-9A-F]{8}\\.Arn>/\\*$`,
						),
						reason: copyReason,
					},
				],
				anyResource: {
					actions: [
						"cloudfront:GetInvalidation",
						"cloudfront:CreateInvalidation",
					],
					reason:
						"The CDK BucketDeployment handler invalidates the distribution after the copy.",
				},
			});
		}
		if (
			id.startsWith("Custom::CDKBucketDeployment") ||
			// The singleton function of AwsCustomResource.
			/^AWS[0-9a-f]{32}$/.test(id)
		) {
			acknowledge(
				child,
				"AwsSolutions-L1",
				"The runtime of this handler function is managed by AWS CDK.",
			);
		}
	}

	if (scope.hosting && scope.identity && scope.backend) {
		addWebAppSuppressions(stack, scope.hosting, scope.identity, scope.backend);
	}

	acknowledge(
		scope.knowledgeBase.bucket,
		"AwsSolutions-S1",
		"The bucket holds fictitious sample reports. Enable server access logging for production data.",
	);
	acknowledgeWildcards(scope.knowledgeBase, {
		wildcards: [
			{
				finding:
					/^Resource::<KnowledgeBaseDocumentsBucket[0-9A-F]{8}\.Arn>\/reports\/\*$/,
				reason:
					"The knowledge base service role reads every object under the reports/ prefix.",
			},
		],
	});
}

/** The findings of the web app, which exists only with deployWebApp. */
function addWebAppSuppressions(
	stack: cdk.Stack,
	hosting: FrontendHosting,
	identity: Identity,
	backend: Backend,
): void {
	acknowledge(
		hosting.bucket,
		"AwsSolutions-S1",
		"The bucket holds the static files of the web app. Enable server access logging for production.",
	);

	const distribution = hosting.distribution;
	acknowledge(
		distribution,
		"AwsSolutions-CFR1",
		"The demo app has no geographic restrictions. Add them if your users are in known countries.",
	);
	acknowledge(
		distribution,
		"AwsSolutions-CFR2",
		"AWS WAF is omitted to keep the sample low cost. Associate a web ACL for production.",
	);
	acknowledge(
		distribution,
		"AwsSolutions-CFR3",
		"Access logging is omitted for the demo. Enable standard logging for production.",
	);
	acknowledge(
		distribution,
		"AwsSolutions-CFR4",
		"The sample uses the default CloudFront domain and certificate. Use a custom domain with TLSv1.2_2021 for production.",
	);

	acknowledge(
		identity.userPool,
		"AwsSolutions-COG2",
		"Demo users sign in with a generated password. Require MFA for real users.",
	);
	acknowledge(
		identity.userPool,
		"AwsSolutions-COG8",
		"The Essentials feature plan supports managed login. The Plus plan adds threat protection for production.",
	);
	acknowledge(
		identity.demoUserPassword,
		"AwsSolutions-SMG4",
		"The secret holds the password of the two demo users. Delete the stack after testing.",
	);
	acknowledgeWildcards(identity, {
		wildcards: [
			{
				finding: /^Resource::<IdentitySetDemoUserPassword[0-9A-F]{8}\.Arn>:\*$/,
				reason:
					"The custom resource provider framework invokes the versions of the function that sets the demo user password.",
			},
		],
	});
	for (const id of ["SetDemoUserPassword", "DemoUserPasswordProvider"]) {
		acknowledge(
			identity.node.findChild(id),
			"AwsSolutions-L1",
			"The sample pins the Python runtime it was tested with, and AWS CDK manages the runtime of the provider framework.",
		);
	}

	acknowledgeWildcards(backend.role, {
		anyResource: {
			actions: [
				"bedrock:AgenticRetrieveStream",
				"bedrock:InvokeModelWithResponseStream",
			],
			reason:
				"These actions of agentic retrieval don't support resource-level permissions. The retrieval inside it is authorized as bedrock:Retrieve on the knowledge base.",
		},
	});

	// The web function construct of AWS CDK keeps the code in a bucket of the
	// stack, and a singleton function copies each new bundle into it.
	const codeBucket = stack.node.tryFindChild("AWSCDKWebFunctionAssetBucket");
	if (codeBucket) {
		acknowledge(
			codeBucket,
			"AwsSolutions-S1",
			"The bucket holds only the code bundle of the web function. Enable server access logging for production.",
		);
	}
	for (const child of stack.node.children) {
		if (child.node.id.startsWith("Custom::S3ObjectCopy")) {
			const copyReason =
				"The AWS CDK handler copies the code bundle of the web function from the asset bucket to the code bucket of the stack.";
			acknowledgeWildcards(child, {
				wildcards: [
					{ finding: /^Action::s3:(DeleteObject|Abort)\*$/, reason: copyReason },
					{ finding: CDK_ASSETS_OBJECTS, reason: copyReason },
					{
						finding:
							/^Resource::<AWSCDKWebFunctionAssetBucket[0-9A-F]{8}\.Arn>\/web-function\/\*$/,
						reason: copyReason,
					},
				],
			});
			acknowledge(
				child,
				"AwsSolutions-L1",
				"The runtime of this handler function is managed by AWS CDK.",
			);
		}
	}
}
