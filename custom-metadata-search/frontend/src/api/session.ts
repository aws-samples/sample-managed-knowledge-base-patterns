import type { UserManager } from "oidc-client-ts";
import { ApiError, type ApiOptions } from "./client";

const REAUTH_KEY = "custom-metadata-search.sign-in-started-at";
/** Don't send the browser to sign in again more often than this. */
const REAUTH_INTERVAL_MS = 60_000;

/**
 * Start sign-in again, unless this page just did. Without the limit, an API
 * that rejects a fresh token would send the browser around in a loop.
 */
function shouldSignInAgain(): boolean {
	try {
		const last = Number(window.sessionStorage.getItem(REAUTH_KEY) ?? 0);
		if (Date.now() - last < REAUTH_INTERVAL_MS) {
			return false;
		}
		window.sessionStorage.setItem(REAUTH_KEY, String(Date.now()));
	} catch {
		// Without session storage there is no way to limit the redirects.
		return false;
	}
	return true;
}

/**
 * Connect the API client to the sign-in session. The user manager is the
 * one that the AuthProvider uses, so a token renewed here also reaches the
 * components that read the session.
 */
export function sessionOptions(userManager: UserManager): ApiOptions {
	function signInAgain() {
		if (shouldSignInAgain()) {
			void userManager.signinRedirect();
		}
	}

	return {
		async getIdToken() {
			let user = await userManager.getUser();
			if (user?.expired) {
				user = await userManager.signinSilent().catch(() => null);
			}
			if (!user?.id_token) {
				signInAgain();
				throw new ApiError(401, "Your session has expired. Sign in again.");
			}
			return user.id_token;
		},
		onUnauthorized: signInAgain,
	};
}
