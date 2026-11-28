import * as cdk from "aws-cdk-lib";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import {
	awsCustomResourceLogGroup,
	bucketDeploymentLogGroup,
} from "../log-groups";
import { LOCAL_ARTIFACTS } from "./bundling";

export interface KnowledgeBaseProps {
	/**
	 * Base name of the knowledge base (`<name>-kb`) and the data source
	 * (`<name>-s3`).
	 */
	readonly name: string;
	/** Local folder with the reports and their .metadata.json files. */
	readonly reportsPath: string;
}

/** The data source reads only this prefix of the bucket. */
export const REPORTS_PREFIX = "reports/";

/**
 * A Managed Knowledge Base over an Amazon S3 bucket of service reports. Each
 * report has a `<name>.metadata.json` file with its custom metadata
 * attributes, which the S3 data source ingests with the report.
 *
 * The searchable metadata fields are not set here. CloudFormation has no
 * property for `metadataConfigurations`, and CreateKnowledgeBase doesn't
 * accept it, so they are set after the deploy with UpdateKnowledgeBase
 * (scripts/03_make_searchable.py, or the web app).
 */
export class KnowledgeBase extends Construct {
	readonly bucket: s3.Bucket;
	readonly serviceRole: iam.Role;
	readonly knowledgeBaseId: string;
	readonly knowledgeBaseArn: string;
	readonly dataSourceId: string;

	constructor(scope: Construct, id: string, props: KnowledgeBaseProps) {
		super(scope, id);
		const { account, region } = cdk.Stack.of(this);

		this.bucket = new s3.Bucket(this, "DocumentsBucket", {
			blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
			objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
			encryption: s3.BucketEncryption.S3_MANAGED,
			bucketKeyEnabled: true,
			enforceSSL: true,
			removalPolicy: cdk.RemovalPolicy.DESTROY,
			autoDeleteObjects: true,
		});
		const documents = new s3deploy.BucketDeployment(this, "Documents", {
			sources: [
				s3deploy.Source.asset(props.reportsPath, { exclude: LOCAL_ARTIFACTS }),
			],
			destinationBucket: this.bucket,
			destinationKeyPrefix: REPORTS_PREFIX,
			// Some accounts cap Lambda memory at 512 MB, and BucketDeployment
			// asks for 1024 MB by default, which those accounts reject.
			memoryLimit: 512,
			logGroup: bucketDeploymentLogGroup(this),
		});

		// The conditions keep knowledge bases in other accounts from using the
		// role (the confused deputy problem).
		this.serviceRole = new iam.Role(this, "ServiceRole", {
			assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com", {
				conditions: {
					StringEquals: { "aws:SourceAccount": account },
					ArnLike: {
						"aws:SourceArn": `arn:aws:bedrock:${region}:${account}:knowledge-base/*`,
					},
				},
			}),
			description:
				"Lets Amazon Bedrock read the custom metadata search sample reports",
		});
		this.serviceRole.addToPolicy(
			new iam.PolicyStatement({
				sid: "ListBucket",
				actions: ["s3:ListBucket"],
				resources: [this.bucket.bucketArn],
				conditions: { StringEquals: { "aws:ResourceAccount": account } },
			}),
		);
		this.serviceRole.addToPolicy(
			new iam.PolicyStatement({
				sid: "ReadReports",
				actions: ["s3:GetObject"],
				resources: [this.bucket.arnForObjects(`${REPORTS_PREFIX}*`)],
				conditions: { StringEquals: { "aws:ResourceAccount": account } },
			}),
		);

		const knowledgeBase = new bedrock.CfnKnowledgeBase(this, "Resource", {
			name: `${props.name}-kb`,
			description: "Custom metadata search sample: monthly service reports",
			roleArn: this.serviceRole.roleArn,
			knowledgeBaseConfiguration: {
				type: "MANAGED",
				managedKnowledgeBaseConfiguration: { embeddingModelType: "MANAGED" },
			},
		});
		this.knowledgeBaseId = knowledgeBase.attrKnowledgeBaseId;
		this.knowledgeBaseArn = knowledgeBase.attrKnowledgeBaseArn;

		const dataSource = new bedrock.CfnDataSource(this, "DataSource", {
			knowledgeBaseId: this.knowledgeBaseId,
			name: `${props.name}-s3`,
			description: `Custom metadata search sample: S3 files under ${REPORTS_PREFIX}`,
			// Remove the indexed content with the data source, so cdk destroy
			// leaves nothing behind.
			dataDeletionPolicy: "DELETE",
			dataSourceConfiguration: {
				type: "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
				managedKnowledgeBaseConnectorConfiguration: {
					deletionProtectionConfiguration: {
						deletionProtectionStatus: "DISABLED",
					},
					connectorParameters: {
						type: "S3",
						version: "1",
						connectionConfiguration: {
							bucketName: this.bucket.bucketName,
							bucketOwnerAccountId: account,
						},
						filterConfiguration: { inclusionPrefixes: [REPORTS_PREFIX] },
						// Every caller can retrieve every report. The department
						// filter of the web app is a metadata filter, not an ACL.
						aclEnabled: false,
					},
				},
			},
		});
		// Bedrock checks that it can read the bucket when the data source is
		// created, so the role's policy and the files come first.
		dataSource.node.addDependency(this.serviceRole, documents);
		this.dataSourceId = dataSource.attrDataSourceId;

		// Sync after every deploy that changes the reports, so the knowledge
		// base is ready without a manual step. The job runs for a few minutes
		// after the deploy finishes; scripts/01_sync.py waits for it.
		const fingerprint = cdk.FileSystem.fingerprint(props.reportsPath, {
			exclude: LOCAL_ARTIFACTS,
		});
		const startIngestion: cr.AwsSdkCall = {
			service: "bedrock-agent",
			action: "StartIngestionJob",
			parameters: {
				knowledgeBaseId: this.knowledgeBaseId,
				dataSourceId: this.dataSourceId,
				description: `reports ${fingerprint.slice(0, 16)}`,
			},
			physicalResourceId: cr.PhysicalResourceId.fromResponse(
				"ingestionJob.ingestionJobId",
			),
		};
		const ingestion = new cr.AwsCustomResource(this, "StartIngestion", {
			onCreate: startIngestion,
			onUpdate: startIngestion,
			// The SDK client name (bedrock-agent) differs from the IAM prefix.
			policy: cr.AwsCustomResourcePolicy.fromStatements([
				new iam.PolicyStatement({
					actions: ["bedrock:StartIngestionJob"],
					resources: [this.knowledgeBaseArn],
				}),
			]),
			logGroup: awsCustomResourceLogGroup(this),
		});
		ingestion.node.addDependency(dataSource);
	}
}
