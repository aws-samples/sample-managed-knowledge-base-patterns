import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { type FormEvent, type ReactNode, useMemo, useState } from "react";
import { type Api, messageOf } from "../api/client";
import type {
	KnowledgeBaseState,
	Question,
	QuestionGroup,
	SearchResponse,
} from "../api/types";
import { score } from "../evaluation/scoring";
import { describeFields, formatTime, searchableNames } from "../format";
import { ResultsTable } from "./ResultsTable";

interface SearchViewProps {
	api: Api;
	state: KnowledgeBaseState;
	questions: Question[];
}

/** The results of one search, with what was true when it ran. */
interface Snapshot {
	at: string;
	response: SearchResponse;
	/** The question of the question set that the query matches, if any. */
	question?: Question;
	searchableFields: string[];
}

const GROUP_LABELS: Record<QuestionGroup, string> = {
	author: "Author",
	model: "Product model",
	project: "Project",
	status: "Status",
	combined: "Combination of attributes",
	control: "Control: report content",
	variant: "Other ways of asking",
};

function questionOptions(questions: Question[]): SelectProps.OptionGroup[] {
	return (Object.keys(GROUP_LABELS) as QuestionGroup[])
		.map((group) => ({
			label: GROUP_LABELS[group],
			options: questions
				.filter((question) => question.group === group)
				.map((question) => ({
					value: question.id,
					label: question.text,
					labelTag: question.id,
					description: question.note,
				})),
		}))
		.filter((group) => group.options.length > 0);
}

function ResultsPanel({
	title,
	snapshot,
	compact,
	action,
}: {
	title: string;
	snapshot: Snapshot;
	compact: boolean;
	action: ReactNode;
}) {
	const { response } = snapshot;
	// The question set names the relevant reports of every department, so it
	// doesn't apply to results that the server limited to one department.
	const question = response.departmentFilter ? undefined : snapshot.question;
	const counted = question
		? score(
				question.expected,
				response.results.map((result) => result.reportId),
			)
		: null;
	const filter = response.departmentFilter
		? ` Filter: department = ${response.departmentFilter}.`
		: "";

	return (
		<Container
			header={
				<Header
					variant="h3"
					actions={action}
					description={`${formatTime(snapshot.at)}. Searchable fields: ${describeFields(snapshot.searchableFields)}.${filter}`}
				>
					{title}: {response.query}
				</Header>
			}
		>
			<SpaceBetween size="s">
				{counted && (
					<Box variant="strong">
						{counted.relevant} of {counted.possible} relevant in the top five
					</Box>
				)}
				<ResultsTable
					results={response.results}
					expected={question?.expected}
					compact={compact}
				/>
			</SpaceBetween>
		</Container>
	);
}

/** Send one query to Retrieve and compare the results with pinned ones. */
export function SearchView({ api, state, questions }: SearchViewProps) {
	const [query, setQuery] = useState("");
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [current, setCurrent] = useState<Snapshot | null>(null);
	const [pinned, setPinned] = useState<Snapshot | null>(null);
	const options = useMemo(() => questionOptions(questions), [questions]);

	const text = query.trim();
	const matched = questions.find((question) => question.text === text);
	const selected =
		options
			.flatMap((group) => group.options)
			.find((option) => option.value === matched?.id) ?? null;

	async function search(event?: FormEvent) {
		event?.preventDefault();
		if (!text || busy) {
			return;
		}
		setBusy(true);
		setError(null);
		// The fields can change while the request runs. Record them as sent.
		const searchableFields = searchableNames(state);
		try {
			const response = await api.search(text);
			setCurrent({
				at: new Date().toISOString(),
				response,
				question: matched,
				searchableFields,
			});
		} catch (failure) {
			setError(messageOf(failure));
		} finally {
			setBusy(false);
		}
	}

	return (
		<SpaceBetween size="l">
			<Container
				header={
					<Header
						variant="h2"
						description="Sends the text as is to the Retrieve API and shows the top five results. The request is the same whether or not fields are searchable."
					>
						Search
					</Header>
				}
			>
				<form onSubmit={(event) => void search(event)}>
					<SpaceBetween size="m">
						<FormField
							label="Question set"
							description={
								state.user.department
									? "Pick a labeled question of the sample to search for it."
									: "Pick a labeled question to see which results are relevant."
							}
						>
							<Select
								selectedOption={selected}
								options={options}
								placeholder="Choose a question"
								filteringType="auto"
								onChange={({ detail }) => {
									const question = questions.find(
										(item) => item.id === detail.selectedOption.value,
									);
									if (question) {
										setQuery(question.text);
									}
								}}
							/>
						</FormField>
						<FormField label="Query">
							<Grid gridDefinition={[{ colspan: 10 }, { colspan: 2 }]}>
								<Input
									type="search"
									name="query"
									value={query}
									placeholder="reports written by Mary Major"
									ariaLabel="Query"
									onChange={({ detail }) => setQuery(detail.value)}
								/>
								<Button
									variant="primary"
									loading={busy}
									disabled={!text}
									formAction="submit"
								>
									Search
								</Button>
							</Grid>
						</FormField>
					</SpaceBetween>
				</form>
			</Container>

			{error && (
				<Alert type="error" header="The search failed">
					{error}
				</Alert>
			)}

			{pinned && (
				<ResultsPanel
					title="Pinned"
					snapshot={pinned}
					compact={current !== null}
					action={<Button onClick={() => setPinned(null)}>Unpin</Button>}
				/>
			)}
			{current && (
				<ResultsPanel
					title="Results"
					snapshot={current}
					compact={pinned !== null}
					action={
						<Button
							iconName="lock-private"
							onClick={() => {
								// The pinned results wait for the next search.
								setPinned(current);
								setCurrent(null);
							}}
						>
							Pin
						</Button>
					}
				/>
			)}

			{current && !pinned && (
				<Box variant="small">
					To compare before and after a change, choose Pin, change the
					searchable fields, and search again. The pinned results stay above
					the new ones.
				</Box>
			)}
			{pinned && !current && (
				<Box variant="small">
					These results are pinned. Change the searchable fields or the query,
					and search again to see the new results below them.
				</Box>
			)}
		</SpaceBetween>
	);
}
