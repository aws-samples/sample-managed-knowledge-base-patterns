import Alert from "@cloudscape-design/components/alert";
import AppLayout from "@cloudscape-design/components/app-layout";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import { useAuth } from "react-oidc-context";
import type { Api } from "./api/client";
import { logoutUrl } from "./auth";
import { Workspace } from "./components/Workspace";
import type { AppConfig } from "./config";

const TITLE = "AnyCompany service report search";

export default function App({ config, api }: { config: AppConfig; api: Api }) {
	const auth = useAuth();
	const email = auth.user?.profile.email;

	async function signOut() {
		await auth.removeUser();
		window.location.assign(logoutUrl(config));
	}

	let content;
	if (auth.isLoading) {
		content = (
			<Box textAlign="center" padding="xxl">
				<Spinner size="large" />
			</Box>
		);
	} else if (auth.error) {
		content = (
			<Alert
				type="error"
				header="Sign-in failed"
				action={
					<Button onClick={() => void auth.signinRedirect()}>Try again</Button>
				}
			>
				{auth.error.message}
			</Alert>
		);
	} else if (!auth.isAuthenticated || !auth.user?.id_token) {
		content = (
			<Container header={<Header variant="h2">Sign in</Header>}>
				<SpaceBetween size="m">
					<Box>
						Sign in as one of the two demo users that the stack created:
						admin@example.com, who can change the searchable fields, or
						quality@example.com, whose searches are limited to the reports of
						the Quality department. Both share the password stored in the AWS
						Secrets Manager secret named in the DemoUserPasswordSecretArn stack
						output.
					</Box>
					<Button variant="primary" onClick={() => void auth.signinRedirect()}>
						Sign in
					</Button>
				</SpaceBetween>
			</Container>
		);
	} else {
		content = <Workspace api={api} />;
	}

	return (
		<>
			<TopNavigation
				identity={{ href: "/", title: TITLE }}
				utilities={
					auth.isAuthenticated
						? [
								{
									type: "menu-dropdown",
									text: email ?? "Signed in",
									iconName: "user-profile",
									items: [{ id: "sign-out", text: "Sign out" }],
									onItemClick: () => void signOut(),
								},
							]
						: []
				}
			/>
			<AppLayout
				navigationHide
				toolsHide
				maxContentWidth={1800}
				content={
					<ContentLayout
						header={
							<Header
								variant="h1"
								description="Find reports by their author, product model, project, or status with searchable metadata fields in Amazon Bedrock Managed Knowledge Base."
							>
								Find service reports by their metadata
							</Header>
						}
					>
						{content}
					</ContentLayout>
				}
			/>
		</>
	);
}
