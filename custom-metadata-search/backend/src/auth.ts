import { CognitoJwtVerifier } from "aws-jwt-verify";
import type { MiddlewareHandler } from "hono";
import type { UserInfo } from "./types.ts";

/** Members of this Cognito group can change the searchable fields. */
export const ADMINS_GROUP = "admins";
/** The user attribute that becomes a metadata filter on every search. */
export const DEPARTMENT_CLAIM = "custom:department";

/** The claims of an ID token that the server reads. */
export type IdTokenClaims = Record<string, unknown>;

/** Verifies an ID token and returns its claims, or throws if it isn't valid. */
export type TokenVerifier = (token: string) => Promise<IdTokenClaims>;

/**
 * Values that the routes read from the request context. They are set per
 * request. One execution environment serves many requests at once, so the
 * identity of a user must never be kept in a module-level variable.
 */
export interface AuthVariables {
	user: UserInfo;
}

/**
 * Return a verifier for the ID tokens of one app client of a user pool. It
 * checks the signature against the keys of the user pool, the issuer, the
 * audience (the app client), the expiry, and that the token is an ID token
 * and not an access token.
 */
export function cognitoVerifier(
	userPoolId: string,
	clientId: string,
): TokenVerifier {
	const verifier = CognitoJwtVerifier.create({
		userPoolId,
		clientId,
		tokenUse: "id",
	});
	return (token) => verifier.verify(token);
}

/** Turn verified claims into the user that the routes work with. */
export function userFromClaims(claims: IdTokenClaims): UserInfo {
	const groups = claims["cognito:groups"];
	const department = claims[DEPARTMENT_CLAIM];
	const email = claims.email;
	return {
		email: typeof email === "string" ? email : null,
		isAdmin: Array.isArray(groups) && groups.includes(ADMINS_GROUP),
		department:
			typeof department === "string" && department !== "" ? department : null,
	};
}

/**
 * Require a valid ID token in `Authorization: Bearer <token>` and put the
 * user into the request context.
 *
 * Lambda has already checked that the request comes from the CloudFront
 * distribution of the web app (IAM authorization of the endpoint). It knows
 * nothing about the web app's users, so this check is the server's job.
 *
 * @param getVerifier Returns the verifier. Called for each request, so that
 *   the server can load its configuration lazily and retry after a failure.
 */
export function requireUser(
	getVerifier: () => Promise<TokenVerifier>,
): MiddlewareHandler<{ Variables: AuthVariables }> {
	return async (c, next) => {
		const match = /^Bearer\s+(\S+)$/i.exec(c.req.header("Authorization") ?? "");
		if (!match) {
			return c.json({ message: "Sign in to use the API." }, 401);
		}
		// A failure to load the verifier is the server's problem, not the
		// caller's, so it isn't caught here and becomes a 500.
		const verify = await getVerifier();
		let claims: IdTokenClaims;
		try {
			claims = await verify(match[1]);
		} catch (error) {
			// Log only the kind of error, such as JwtExpiredError. Its message
			// can quote parts of the token, and the caller learns neither.
			console.warn(
				"ID token rejected:",
				error instanceof Error ? error.constructor.name : "unknown error",
			);
			return c.json({ message: "The session isn't valid. Sign in again." }, 401);
		}
		c.set("user", userFromClaims(claims));
		await next();
	};
}

/** Allow only members of the admins group. Use after `requireUser`. */
export const requireAdmin: MiddlewareHandler<{
	Variables: AuthVariables;
}> = async (c, next) => {
	if (!c.get("user").isAdmin) {
		return c.json(
			{ message: "Only administrators can change the searchable fields." },
			403,
		);
	}
	await next();
};
