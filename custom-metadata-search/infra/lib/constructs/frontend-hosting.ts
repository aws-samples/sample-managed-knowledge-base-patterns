import * as cdk from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import { Construct } from "constructs";
import { bucketDeploymentLogGroup } from "../log-groups";
import { viteAppBundling } from "./bundling";

export interface FrontendHostingProps {
	/**
	 * Domain name of the Lambda Web Function endpoint that serves /api/*, in
	 * the same stack as this construct.
	 */
	readonly apiDomainName: string;
	/** Origins that the app may connect to besides its own (Amazon Cognito). */
	readonly connectSources: string[];
}

/** Runtime configuration of the web app, served as /config.json. */
export interface FrontendConfig {
	readonly region: string;
	readonly userPoolId: string;
	readonly userPoolClientId: string;
	readonly cognitoDomain: string;
}

/** The API of the web app is under this path of the distribution. */
export const API_PATH_PATTERN = "/api/*";

/**
 * How long CloudFront waits for the next packet from the API. The answers
 * of POST /api/ask stream for longer than this, so the server sends a
 * heartbeat every 15 seconds to keep the connection open.
 */
const API_READ_TIMEOUT = cdk.Duration.seconds(60);

/**
 * One CloudFront distribution in front of two origins, both reachable only
 * through it with origin access control (OAC):
 *
 * - the default behavior serves the React app from a private S3 bucket
 * - /api/* goes to the Lambda Web Function endpoint, so the app calls its
 *   API on its own origin and needs no CORS
 *
 * The distribution is created first so that its URL can be registered as
 * the Cognito callback URL. The app itself is deployed later with
 * `deploy()`.
 */
export class FrontendHosting extends Construct {
	readonly bucket: s3.Bucket;
	readonly distribution: cloudfront.Distribution;

	constructor(scope: Construct, id: string, props: FrontendHostingProps) {
		super(scope, id);
		const suffix = cdk.Names.uniqueId(this).slice(-8);

		this.bucket = new s3.Bucket(this, "Bucket", {
			blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
			encryption: s3.BucketEncryption.S3_MANAGED,
			enforceSSL: true,
			removalPolicy: cdk.RemovalPolicy.DESTROY,
			autoDeleteObjects: true,
		});

		const contentSecurityPolicy = [
			"default-src 'self'",
			"script-src 'self'",
			// Cloudscape components set inline styles.
			"style-src 'self' 'unsafe-inline'",
			"img-src 'self' data:",
			"font-src 'self' data:",
			`connect-src 'self' ${props.connectSources.join(" ")}`,
			"object-src 'none'",
			"base-uri 'self'",
			"form-action 'self'",
			"frame-ancestors 'none'",
		].join("; ");
		const securityHeaders = new cloudfront.ResponseHeadersPolicy(
			this,
			"SecurityHeaders",
			{
				// The generated name starts with the stack name, and CloudFront
				// reserves the "Managed" prefix for AWS managed policies.
				responseHeadersPolicyName: `SecurityHeaders-${suffix}`,
				securityHeadersBehavior: {
					contentSecurityPolicy: { contentSecurityPolicy, override: true },
					strictTransportSecurity: {
						accessControlMaxAge: cdk.Duration.days(365),
						includeSubdomains: true,
						override: true,
					},
					contentTypeOptions: { override: true },
					frameOptions: {
						frameOption: cloudfront.HeadersFrameOption.DENY,
						override: true,
					},
					referrerPolicy: {
						referrerPolicy: cloudfront.HeadersReferrerPolicy.NO_REFERRER,
						override: true,
					},
				},
			},
		);

		// A Lambda Web Function origin supports only this signing behavior:
		// CloudFront signs every request in its own header and passes the
		// viewer's Authorization header (the Cognito ID token) to the server
		// unchanged. The origin type is the same as for Lambda function URLs.
		const apiAccessControl = new cloudfront.FunctionUrlOriginAccessControl(
			this,
			"ApiAccessControl",
			{
				description: "Signs requests to the custom metadata search sample API",
				signing: cloudfront.Signing.SIGV4_ALWAYS_AMZ_AUTH,
			},
		);

		// CloudFront removes the viewer's Authorization header from GET and
		// HEAD requests unless the header is in the cache policy. The TTLs
		// can't all be 0 then, so cache for at most one second, with the
		// token in the cache key. The server also sends Cache-Control:
		// no-store, which CloudFront honors, so API responses aren't cached.
		const apiCachePolicy = new cloudfront.CachePolicy(this, "ApiCachePolicy", {
			cachePolicyName: `ApiAuthorization-${suffix}`,
			comment: "Forwards Authorization to the API. Responses are no-store.",
			minTtl: cdk.Duration.seconds(0),
			defaultTtl: cdk.Duration.seconds(0),
			maxTtl: cdk.Duration.seconds(1),
			headerBehavior: cloudfront.CacheHeaderBehavior.allowList("Authorization"),
			queryStringBehavior: cloudfront.CacheQueryStringBehavior.all(),
			cookieBehavior: cloudfront.CacheCookieBehavior.none(),
		});

		this.distribution = new cloudfront.Distribution(this, "Distribution", {
			comment: "Custom metadata search sample web app",
			defaultRootObject: "index.html",
			defaultBehavior: {
				origin: origins.S3BucketOrigin.withOriginAccessControl(this.bucket),
				viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
				cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
				responseHeadersPolicy: securityHeaders,
			},
			additionalBehaviors: {
				[API_PATH_PATTERN]: {
					origin: new origins.HttpOrigin(props.apiDomainName, {
						protocolPolicy: cloudfront.OriginProtocolPolicy.HTTPS_ONLY,
						originSslProtocols: [cloudfront.OriginSslPolicy.TLS_V1_2],
						originAccessControlId: apiAccessControl.originAccessControlId,
						readTimeout: API_READ_TIMEOUT,
					}),
					viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
					allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
					cachePolicy: apiCachePolicy,
					// The endpoint answers 404 when the Host header names the
					// distribution, so forward everything except Host.
					originRequestPolicy:
						cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
					responseHeadersPolicy: securityHeaders,
					// Compression would buffer the server-sent events of /api/ask.
					compress: false,
				},
			},
			priceClass: cloudfront.PriceClass.PRICE_CLASS_100,
		});
	}

	/** HTTPS origin of the web app, without a trailing slash. */
	get url(): string {
		return `https://${this.distribution.distributionDomainName}`;
	}

	/** Build the app and publish it with its runtime configuration. */
	deploy(appPath: string, config: FrontendConfig): void {
		new s3deploy.BucketDeployment(this, "Deployment", {
			sources: [
				s3deploy.Source.asset(appPath, {
					bundling: viteAppBundling(appPath),
					exclude: ["node_modules", "dist", "coverage", "public/config.json"],
				}),
				s3deploy.Source.jsonData("config.json", config),
			],
			destinationBucket: this.bucket,
			cacheControl: [s3deploy.CacheControl.noCache()],
			distribution: this.distribution,
			distributionPaths: ["/*"],
			memoryLimit: 512,
			logGroup: bucketDeploymentLogGroup(this),
		});
	}
}
