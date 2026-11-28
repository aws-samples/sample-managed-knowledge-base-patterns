import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import Toggle from "@cloudscape-design/components/toggle";
import { useState } from "react";
import { ApiError, messageOf } from "../api/client";
import type { FieldState, KnowledgeBaseState } from "../api/types";
import { searchableNames } from "../format";

interface FieldsViewProps {
	state: KnowledgeBaseState;
	/** Send the fields and wait until the knowledge base is done updating. */
	onApply: (searchable: string[]) => Promise<KnowledgeBaseState>;
}

/** The fields that the blog post makes searchable. */
const BLOG_FIELDS = ["author", "product_model", "projects", "status"];

const DESCRIPTIONS: Record<string, string> = {
	author: "The person who wrote the report.",
	product_model: "The product model that the report covers.",
	projects: "The projects of the report, with other names that users type.",
	status: "approved, draft, or archived.",
	department:
		"Used in metadata filters. The blog post doesn't make it searchable.",
	doc_id: "An internal ID. The blog post doesn't make it searchable.",
};

type Outcome = {
	type: "success" | "warning" | "error";
	header: string;
	text: string;
} | null;

function sameNames(a: string[], b: string[]): boolean {
	return a.length === b.length && a.every((name) => b.includes(name));
}

function outcomeOf(state: KnowledgeBaseState): Outcome {
	if (state.status === "ACTIVE") {
		return {
			type: "success",
			header: "The searchable fields are applied",
			text: "The knowledge base is ACTIVE again, and the reports didn't need another sync. Results can take about a minute to settle. Run your questions twice, about a minute apart, and compare when both runs agree.",
		};
	}
	if (state.status === "UPDATING") {
		return {
			type: "warning",
			header: "The knowledge base is still updating",
			text: "The update is taking longer than usual. Choose Refresh in a moment to check the status.",
		};
	}
	return {
		type: "error",
		header: `The update ended with status ${state.status}`,
		text:
			state.failureReasons.join(" ") ||
			"The fields keep their previous values. Check the status of the knowledge base.",
	};
}

/** Choose which metadata fields the knowledge base matches questions against. */
export function FieldsView({ state, onApply }: FieldsViewProps) {
	const current = searchableNames(state);
	// The user's unsaved choice. Without one, the toggles follow the knowledge base.
	const [draft, setDraft] = useState<string[] | null>(null);
	const [applying, setApplying] = useState(false);
	const [outcome, setOutcome] = useState<Outcome>(null);

	const { isAdmin } = state.user;
	const selected = draft ?? current;
	const updating = applying || state.status === "UPDATING";
	const changed = !sameNames(selected, current);

	function choose(names: string[]) {
		// Keep the order of the fields, whatever order the user toggled them in.
		const ordered = state.fields
			.map((field) => field.name)
			.filter((name) => names.includes(name));
		setDraft(ordered);
		setOutcome(null);
	}

	async function apply() {
		setApplying(true);
		setOutcome(null);
		try {
			const updated = await onApply(selected);
			setOutcome(outcomeOf(updated));
			if (updated.status === "ACTIVE") {
				setDraft(null);
			}
		} catch (failure) {
			setOutcome({
				type: "error",
				header:
					failure instanceof ApiError && failure.status === 403
						? "Only administrators can change the searchable fields"
						: "The update failed",
				text: messageOf(failure),
			});
		} finally {
			setApplying(false);
		}
	}

	return (
		<SpaceBetween size="l">
			{!isAdmin && (
				<Alert type="info" header="Read-only">
					Only members of the admins group can change the searchable fields. You
					can see the current settings.
				</Alert>
			)}
			<Container
				header={
					<Header
						variant="h2"
						description="A searchable field takes part in ranking: the knowledge base matches each question against its values. It isn't a filter and it isn't an authorization boundary."
						actions={
							isAdmin && (
								<SpaceBetween direction="horizontal" size="xs">
									<Button
										disabled={updating}
										onClick={() => choose(BLOG_FIELDS)}
									>
										The four fields of the blog post
									</Button>
									<Button disabled={updating} onClick={() => choose([])}>
										None
									</Button>
									<Button
										variant="primary"
										loading={updating}
										disabled={!changed}
										onClick={() => void apply()}
									>
										Apply
									</Button>
								</SpaceBetween>
							)
						}
					>
						Searchable fields
					</Header>
				}
			>
				<SpaceBetween size="m">
					<Table<FieldState>
						variant="embedded"
						trackBy="name"
						items={state.fields}
						columnDefinitions={[
							{
								id: "name",
								header: "Field",
								cell: (field) => <Box variant="code">{field.name}</Box>,
								isRowHeader: true,
							},
							{ id: "type", header: "Type", cell: (field) => field.type },
							{
								id: "searchable",
								header: "Searchable",
								cell: (field) => (
									<Toggle
										checked={selected.includes(field.name)}
										disabled={!isAdmin || updating}
										ariaLabel={`Make ${field.name} searchable`}
										onChange={({ detail }) =>
											choose(
												detail.checked
													? [...selected, field.name]
													: selected.filter((name) => name !== field.name),
											)
										}
									>
										{selected.includes(field.name) ? "Searchable" : "Not searchable"}
									</Toggle>
								),
							},
							{
								id: "now",
								header: "On the knowledge base now",
								cell: (field) =>
									field.searchable ? "Searchable" : "Not searchable",
							},
							{
								id: "description",
								header: "In the sample reports",
								cell: (field) => DESCRIPTIONS[field.name] ?? "-",
							},
						]}
					/>
					<Box variant="small">
						Apply sends the whole list with UpdateKnowledgeBase, and the list
						replaces the current one. The knowledge base changes to UPDATING and
						back to ACTIVE, usually within a minute. The type of a field can't
						change after it is set.
					</Box>
				</SpaceBetween>
			</Container>
			{updating && !outcome && (
				<Alert type="info" header="Updating the knowledge base">
					Waiting for the status to return to ACTIVE.
				</Alert>
			)}
			{outcome && (
				<Alert type={outcome.type} header={outcome.header}>
					{outcome.text}
				</Alert>
			)}
		</SpaceBetween>
	);
}
