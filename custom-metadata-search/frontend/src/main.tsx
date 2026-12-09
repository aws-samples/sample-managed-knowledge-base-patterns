import "@cloudscape-design/global-styles/index.css";
import Alert from "@cloudscape-design/components/alert";
import { UserManager } from "oidc-client-ts";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AuthProvider } from "react-oidc-context";
import App from "./App";
import { createApi } from "./api/client";
import { sessionOptions } from "./api/session";
import { clearSigninParameters, oidcSettings } from "./auth";
import { loadConfig } from "./config";

const root = createRoot(document.getElementById("root") as HTMLElement);

loadConfig()
	.then((config) => {
		// One user manager for the sign-in state and for the API client, so
		// both see the same session.
		const userManager = new UserManager(oidcSettings(config));
		const api = createApi(sessionOptions(userManager));
		root.render(
			<StrictMode>
				<AuthProvider
					userManager={userManager}
					onSigninCallback={clearSigninParameters}
				>
					<App config={config} api={api} />
				</AuthProvider>
			</StrictMode>,
		);
	})
	.catch((error: unknown) => {
		root.render(
			<Alert type="error" header="Configuration error">
				{error instanceof Error ? error.message : String(error)}
			</Alert>,
		);
	});
