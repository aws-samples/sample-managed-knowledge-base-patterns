import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator, {
	type StatusIndicatorProps,
} from "@cloudscape-design/components/status-indicator";

const STATUS_TYPES: Record<string, StatusIndicatorProps.Type> = {
	ACTIVE: "success",
	COMPLETE: "success",
	SUCCEEDED: "success",
	CREATING: "in-progress",
	UPDATING: "loading",
	STARTING: "in-progress",
	IN_PROGRESS: "loading",
	STOPPING: "in-progress",
	STOPPED: "stopped",
	FAILED: "error",
	UPDATE_UNSUCCESSFUL: "error",
	DELETE_UNSUCCESSFUL: "error",
};

/** A status of the knowledge base, a sync, or a trace step, with its icon. */
export function Status({ status }: { status: string }) {
	return (
		<StatusIndicator type={STATUS_TYPES[status] ?? "info"}>
			{status}
		</StatusIndicator>
	);
}

/** The names of the searchable fields, or a note that there are none. */
export function FieldBadges({ names }: { names: string[] }) {
	if (names.length === 0) {
		return <Box color="text-status-inactive">None</Box>;
	}
	return (
		<SpaceBetween direction="horizontal" size="xs">
			{names.map((name) => (
				<Badge key={name} color="blue">
					{name}
				</Badge>
			))}
		</SpaceBetween>
	);
}
