import * as path from "node:path";
import * as cdk from "aws-cdk-lib";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { LOCAL_ARTIFACTS } from "./bundling";

/** A user that the stack creates for trying the web app. */
export interface DemoUser {
	readonly email: string;
	/** Member of the admins group, who can change the searchable fields. */
	readonly admin?: boolean;
	/** Value of custom:department. The server filters this user's searches to it. */
	readonly department?: string;
}

export interface IdentityProps {
	/** Prefix of the Cognito domain for managed login. */
	readonly domainPrefix: string;
	readonly demoUsers: DemoUser[];
}

/** Members of this group can change the searchable metadata fields. */
export const ADMINS_GROUP = "admins";
/** The user attribute that the server turns into a metadata filter. */
export const DEPARTMENT_ATTRIBUTE = "department";

/**
 * Amazon Cognito user pool that stands in for the corporate identity
 * provider. The ID token carries the user's groups (`cognito:groups`) and
 * department (`custom:department`), which the web function reads after it
 * verifies the token.
 *
 * The app client is added later with `addWebClient()`, because its callback
 * URL is the URL of the distribution, which is created after the user pool.
 */
export class Identity extends Construct {
	readonly userPool: cognito.UserPool;
	readonly domain: cognito.UserPoolDomain;
	readonly demoUserPassword: secretsmanager.Secret;

	constructor(scope: Construct, id: string, props: IdentityProps) {
		super(scope, id);

		// Users cannot sign themselves up, because the department attribute
		// decides which reports a user can search.
		this.userPool = new cognito.UserPool(this, "UserPool", {
			featurePlan: cognito.FeaturePlan.ESSENTIALS,
			selfSignUpEnabled: false,
			signInAliases: { email: true },
			standardAttributes: { email: { required: true, mutable: false } },
			customAttributes: {
				[DEPARTMENT_ATTRIBUTE]: new cognito.StringAttribute({
					minLen: 1,
					maxLen: 64,
					mutable: true,
				}),
			},
			passwordPolicy: {
				minLength: 12,
				requireLowercase: true,
				requireUppercase: true,
				requireDigits: true,
				requireSymbols: true,
			},
			accountRecovery: cognito.AccountRecovery.NONE,
			removalPolicy: cdk.RemovalPolicy.DESTROY,
		});

		this.domain = this.userPool.addDomain("Domain", {
			cognitoDomain: { domainPrefix: props.domainPrefix },
			managedLoginVersion: cognito.ManagedLoginVersion.NEWER_MANAGED_LOGIN,
		});

		this.demoUserPassword = this.createDemoUsers(props.demoUsers);
	}

	/**
	 * Add the app client of the single-page app.
	 *
	 * @param callbackUrls Allowed sign-in callback and sign-out URLs.
	 */
	addWebClient(callbackUrls: string[]): cognito.UserPoolClient {
		// Public client for the single-page app: authorization code flow with
		// PKCE and no client secret.
		const webClient = this.userPool.addClient("WebClient", {
			generateSecret: false,
			oAuth: {
				flows: { authorizationCodeGrant: true },
				scopes: [
					cognito.OAuthScope.OPENID,
					cognito.OAuthScope.EMAIL,
					cognito.OAuthScope.PROFILE,
				],
				callbackUrls,
				logoutUrls: callbackUrls,
			},
			supportedIdentityProviders: [
				cognito.UserPoolClientIdentityProvider.COGNITO,
			],
			// The client can read every attribute, so the ID token carries
			// custom:department. It can write only the email, which is
			// immutable, so a user can't change their own department.
			writeAttributes: new cognito.ClientAttributes().withStandardAttributes({
				email: true,
			}),
			preventUserExistenceErrors: true,
			accessTokenValidity: cdk.Duration.hours(1),
			idTokenValidity: cdk.Duration.hours(1),
			refreshTokenValidity: cdk.Duration.hours(12),
		});

		new cognito.CfnManagedLoginBranding(this, "ManagedLoginBranding", {
			userPoolId: this.userPool.userPoolId,
			clientId: webClient.userPoolClientId,
			useCognitoProvidedValues: true,
		});
		return webClient;
	}

	/**
	 * Create the demo users with verified emails and one generated password
	 * stored in AWS Secrets Manager. The password never appears in the
	 * template, the stack events, the logs, or the repository.
	 */
	private createDemoUsers(demoUsers: DemoUser[]): secretsmanager.Secret {
		const secret = new secretsmanager.Secret(this, "DemoUserPassword", {
			description:
				"Password of the demo users of the custom metadata search sample",
			generateSecretString: {
				passwordLength: 20,
				requireEachIncludedType: true,
				excludeCharacters: "\"'\\`",
			},
		});

		const admins = new cognito.CfnUserPoolGroup(this, "AdminsGroup", {
			userPoolId: this.userPool.userPoolId,
			groupName: ADMINS_GROUP,
			description: "Can change the searchable metadata fields",
		});

		const users = demoUsers.map((demoUser, index) => {
			const user = new cognito.CfnUserPoolUser(this, `DemoUser${index}`, {
				userPoolId: this.userPool.userPoolId,
				username: demoUser.email,
				userAttributes: [
					{ name: "email", value: demoUser.email },
					{ name: "email_verified", value: "true" },
					...(demoUser.department
						? [
								{
									name: `custom:${DEPARTMENT_ATTRIBUTE}`,
									value: demoUser.department,
								},
							]
						: []),
				],
				messageAction: "SUPPRESS",
			});
			if (demoUser.admin) {
				const membership = new cognito.CfnUserPoolUserToGroupAttachment(
					this,
					`DemoUser${index}Admin`,
					{
						userPoolId: this.userPool.userPoolId,
						groupName: ADMINS_GROUP,
						username: demoUser.email,
					},
				);
				membership.node.addDependency(user, admins);
			}
			return user;
		});

		// CloudFormation does not resolve secure dynamic references inside
		// custom resource properties, and any resolved value would appear in
		// the stack events and in the provider logs. The function reads the
		// secret itself, so only its ARN is a property.
		const setPassword = new lambda.Function(this, "SetDemoUserPassword", {
			description: "Sets the password of the demo users from the secret",
			runtime: lambda.Runtime.PYTHON_3_14,
			architecture: lambda.Architecture.ARM_64,
			handler: "demo_user_password.handler",
			code: lambda.Code.fromAsset(
				path.join(__dirname, "..", "..", "functions", "demo_user_password"),
				{ exclude: LOCAL_ARTIFACTS },
			),
			timeout: cdk.Duration.seconds(30),
			logGroup: new logs.LogGroup(this, "SetDemoUserPasswordLogs", {
				retention: logs.RetentionDays.ONE_MONTH,
				removalPolicy: cdk.RemovalPolicy.DESTROY,
			}),
		});
		secret.grantRead(setPassword);
		setPassword.addToRolePolicy(
			new iam.PolicyStatement({
				actions: ["cognito-idp:AdminSetUserPassword"],
				resources: [this.userPool.userPoolArn],
			}),
		);
		const provider = new cr.Provider(this, "DemoUserPasswordProvider", {
			onEventHandler: setPassword,
			logGroup: new logs.LogGroup(this, "DemoUserPasswordProviderLogs", {
				retention: logs.RetentionDays.ONE_MONTH,
				removalPolicy: cdk.RemovalPolicy.DESTROY,
			}),
		});
		const password = new cdk.CustomResource(this, "DemoUserPasswordSetting", {
			serviceToken: provider.serviceToken,
			resourceType: "Custom::DemoUserPassword",
			properties: {
				SecretArn: secret.secretArn,
				UserPoolId: this.userPool.userPoolId,
				Usernames: demoUsers.map((demoUser) => demoUser.email),
			},
		});
		for (const user of users) {
			password.node.addDependency(user);
		}
		return secret;
	}
}
