import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { KnowledgeBaseState, SyncSummary } from "../api/types";
import { formatTime, searchableNames } from "../format";
import { FieldBadges, Status } from "./display";

interface StatusPanelProps {
	state: KnowledgeBaseState;
	refreshing: boolean;
	onRefresh: () => void;
}

function syncCounts(sync: SyncSummary): string {
	const count = (key: string) => sync.statistics[key] ?? 0;
	const indexed =
		count("numberOfNewDocumentsIndexed") +
		count("numberOfModifiedDocumentsIndexed");
	return `Scanned ${count("numberOfDocumentsScanned")}, indexed ${indexed}, failed ${count("numberOfDocumentsFailed")}`;
}

/** The state of the knowledge base, shown above every tab. */
export function StatusPanel({
	state,
	refreshing,
	onRefresh,
}: StatusPanelProps) {
	const { lastSync, user } = state;
	const failures = [
		...state.failureReasons,
		...(lastSync?.failureReasons ?? []),
	];

	return (
		<SpaceBetween size="m">
			<Container
				header={
					<Header
						variant="h2"
						description={state.name}
						actions={
							<Button
								iconName="refresh"
								loading={refreshing}
								onClick={onRefresh}
								ariaLabel="Refresh the status"
							>
								Refresh
							</Button>
						}
					>
						Knowledge base
					</Header>
				}
			>
				<KeyValuePairs
					columns={4}
					items={[
						{ label: "Status", value: <Status status={state.status} /> },
						{
							label: "Searchable fields",
							value: <FieldBadges names={searchableNames(state)} />,
						},
						{
							label: "Latest sync",
							value: lastSync ? (
								<SpaceBetween size="xxs">
									<Status status={lastSync.status} />
									<Box variant="small">
										{formatTime(lastSync.updatedAt ?? lastSync.startedAt)}
									</Box>
									<Box variant="small">{syncCounts(lastSync)}</Box>
								</SpaceBetween>
							) : (
								<Box color="text-status-inactive">No sync yet</Box>
							),
						},
						{
							label: "Signed in as",
							value: (
								<SpaceBetween size="xxs">
									<Box>{user.email ?? "Unknown user"}</Box>
									<Box variant="small">
										{user.isAdmin
											? "Administrator: can change the searchable fields"
											: "An assigned department is required to search and ask."}
									</Box>
									{user.department && (
										<Box variant="small">Department: {user.department}</Box>
									)}
								</SpaceBetween>
							),
						},
					]}
				/>
			</Container>
			{failures.length > 0 && (
				<Alert type="error" header="The knowledge base reported a failure">
					{failures.map((reason) => (
						<Box key={reason}>{reason}</Box>
					))}
				</Alert>
			)}
			{!user.isAdmin && user.department && (
				<Alert
					type="info"
					header={`Limited to the ${user.department} department`}
				>
					Every search and every question that you send returns only reports
					from the {user.department} department. The server adds this metadata
					filter from your sign-in, not from the text of the question.
					Searchable fields then rank the reports within that set.
				</Alert>
			)}
		</SpaceBetween>
	);
}
