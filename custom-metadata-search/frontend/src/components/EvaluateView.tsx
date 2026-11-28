import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import ProgressBar from "@cloudscape-design/components/progress-bar";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { type Api, isAbort, messageOf } from "../api/client";
import type { KnowledgeBaseState, Question } from "../api/types";
import { mapWithConcurrency } from "../evaluation/runner";
import {
	agreement,
	type EvaluationRun,
	formatScore,
	type GroupRow,
	type QuestionScore,
	scoreQuestion,
	summarizeGroups,
	variantScores,
} from "../evaluation/scoring";
import { addRun, loadRuns, saveRuns } from "../evaluation/storage";
import { describeFields, formatTime, searchableNames } from "../format";

interface EvaluateViewProps {
	api: Api;
	state: KnowledgeBaseState;
	questions: Question[];
}

/** Searches that run at the same time. More can be throttled. */
const CONCURRENCY = 3;

const NO_RUN: SelectProps.Option = { value: "", label: "No run" };

function runOption(run: EvaluationRun): SelectProps.Option {
	return {
		value: run.id,
		label: formatTime(run.startedAt),
		description: `Searchable fields: ${describeFields(run.searchableFields)}`,
	};
}

/** One row of a comparison: the same question or group in both runs. */
interface Pair<T> {
	key: string;
	before?: T;
	after?: T;
}

/** Line up the rows of two runs by key, in the order of the first run that has them. */
function pair<T>(
	before: T[] | undefined,
	after: T[] | undefined,
	keyOf: (item: T) => string,
): Pair<T>[] {
	const afterByKey = new Map((after ?? []).map((item) => [keyOf(item), item]));
	const beforeByKey = new Map(
		(before ?? []).map((item) => [keyOf(item), item]),
	);
	return (before ?? after ?? []).map((item) => {
		const key = keyOf(item);
		return { key, before: beforeByKey.get(key), after: afterByKey.get(key) };
	});
}

const NO_WRAP = { whiteSpace: "nowrap" } as const;

/** The score of a question and the reports it returned. A report ID doesn't wrap. */
function describeReturned(item: QuestionScore | undefined): ReactNode {
	if (!item) {
		return "-";
	}
	if (item.returned.length === 0) {
		return `${formatScore(item)}: no results`;
	}
	return (
		<>
			{formatScore(item)}:{" "}
			{item.returned.map((report, index) => (
				<Fragment key={`${index}-${report}`}>
					<span style={NO_WRAP}>
						{report}
						{index < item.returned.length - 1 ? "," : ""}
					</span>{" "}
				</Fragment>
			))}
		</>
	);
}

/** Run the question set and compare two runs, as the blog post's tables do. */
export function EvaluateView({ api, state, questions }: EvaluateViewProps) {
	const [runs, setRuns] = useState<EvaluationRun[]>(loadRuns);
	const [beforeId, setBeforeId] = useState(() => runs[1]?.id ?? "");
	const [afterId, setAfterId] = useState(() => runs[0]?.id ?? "");
	const [progress, setProgress] = useState<number | null>(null);
	const [error, setError] = useState<string | null>(null);
	const controller = useRef<AbortController | null>(null);

	useEffect(() => () => controller.current?.abort(), []);

	if (!state.user.isAdmin) {
		return (
			<Alert type="info" header="Evaluation is for administrators">
				{state.user.department
					? `Your searches are limited to the ${state.user.department} department, so the counts wouldn't compare with the question set, which covers every department.`
					: "Sign in as a member of the admins group to run the question set."}
			</Alert>
		);
	}

	const running = progress !== null;
	const before = runs.find((run) => run.id === beforeId);
	const after = runs.find((run) => run.id === afterId);
	const options = [NO_RUN, ...runs.map(runOption)];
	const selectedOption = (id: string) =>
		options.find((option) => option.value === id) ?? NO_RUN;

	async function run() {
		const abort = new AbortController();
		controller.current = abort;
		setProgress(0);
		setError(null);
		const startedAt = new Date().toISOString();
		const searchableFields = searchableNames(state);
		try {
			const scores = await mapWithConcurrency(
				questions,
				CONCURRENCY,
				async (question) => {
					const response = await api.search(question.text, abort.signal);
					return scoreQuestion(
						question,
						response.results.map((result) => result.reportId),
					);
				},
				{
					signal: abort.signal,
					onProgress: (done, total) =>
						setProgress(Math.round((done / total) * 100)),
				},
			);
			const finished: EvaluationRun = {
				id: crypto.randomUUID(),
				startedAt,
				searchableFields,
				scores,
			};
			const updated = addRun(runs, finished);
			setRuns(updated);
			saveRuns(updated);
			// The new run becomes After, and the run it replaces becomes Before.
			setBeforeId(after && updated.includes(after) ? after.id : "");
			setAfterId(finished.id);
		} catch (failure) {
			if (!isAbort(failure)) {
				setError(messageOf(failure));
			}
		} finally {
			setProgress(null);
		}
	}

	function clear() {
		setRuns([]);
		saveRuns([]);
		setBeforeId("");
		setAfterId("");
	}

	const groups = pair<GroupRow>(
		before && summarizeGroups(before.scores),
		after && summarizeGroups(after.scores),
		(row) => row.key,
	);
	const variants = pair<QuestionScore>(
		before && variantScores(before.scores),
		after && variantScores(after.scores),
		(item) => item.id,
	);
	const all = pair<QuestionScore>(
		before?.scores,
		after?.scores,
		(item) => item.id,
	);
	const agreed =
		before && after ? agreement(before.scores, after.scores) : null;
	const first = <T,>(row: Pair<T>) => (row.before ?? row.after) as T;

	return (
		<SpaceBetween size="l">
			<Container
				header={
					<Header
						variant="h2"
						description={`Sends the ${questions.length} labeled questions to the Retrieve API, ${CONCURRENCY} at a time, and counts the relevant reports in the top five results of each. Runs are saved in this browser only.`}
						actions={
							<SpaceBetween direction="horizontal" size="xs">
								<Button disabled={running || runs.length === 0} onClick={clear}>
									Delete saved runs
								</Button>
								{running ? (
									<Button onClick={() => controller.current?.abort()}>
										Stop
									</Button>
								) : (
									<Button
										variant="primary"
										disabled={
											questions.length === 0 || state.status === "UPDATING"
										}
										onClick={() => void run()}
									>
										Run the question set
									</Button>
								)}
							</SpaceBetween>
						}
					>
						Evaluate
					</Header>
				}
			>
				<SpaceBetween size="m">
					{running && (
						<ProgressBar
							value={progress}
							label="Running the question set"
							ariaLabel="Progress of the run"
						/>
					)}
					<ColumnLayout columns={2}>
						<FormField
							label="Before"
							description="For example, a run with no searchable fields."
						>
							<Select
								selectedOption={selectedOption(beforeId)}
								options={options}
								disabled={running}
								onChange={({ detail }) =>
									setBeforeId(detail.selectedOption.value ?? "")
								}
							/>
						</FormField>
						<FormField
							label="After"
							description="For example, a run after you applied the four fields."
						>
							<Select
								selectedOption={selectedOption(afterId)}
								options={options}
								disabled={running}
								onChange={({ detail }) =>
									setAfterId(detail.selectedOption.value ?? "")
								}
							/>
						</FormField>
					</ColumnLayout>
					<Box variant="small">
						Results can take about a minute to settle after the searchable
						fields change. Run the questions twice, about a minute apart, and
						record the numbers when both runs agree.
					</Box>
				</SpaceBetween>
			</Container>

			{error && (
				<Alert type="error" header="The run failed">
					{error}
				</Alert>
			)}

			{agreed && (
				<Alert
					type={agreed.same === agreed.compared ? "success" : "info"}
					header={`The two runs returned the same reports for ${agreed.same} of ${agreed.compared} questions`}
				>
					{agreed.same === agreed.compared
						? "With the same searchable fields, this means that the results have settled."
						: "With the same searchable fields, wait a minute and run again. With different fields, this is the effect of the change."}
				</Alert>
			)}

			{(before || after) && (
				<SpaceBetween size="l">
					<Table<Pair<GroupRow>>
						header={
							<Header
								variant="h3"
								description="Relevant results in the top five. Each question counts at most five."
							>
								By group
							</Header>
						}
						trackBy="key"
						items={groups}
						columnDefinitions={[
							{
								id: "questions",
								header: "Questions",
								cell: (row) => `${first(row).label} (${first(row).questions})`,
								isRowHeader: true,
							},
							{
								id: "before",
								header: "Before",
								cell: (row) => formatScore(row.before),
							},
							{
								id: "after",
								header: "After",
								cell: (row) => formatScore(row.after),
							},
						]}
					/>
					<Table<Pair<QuestionScore>>
						header={
							<Header
								variant="h3"
								description="Relevant results in the top five for different ways of asking."
							>
								Other ways of asking
							</Header>
						}
						trackBy="key"
						items={variants}
						columnDefinitions={[
							{
								id: "question",
								header: "Question",
								cell: (row) => first(row).text,
								isRowHeader: true,
							},
							{
								id: "note",
								header: "What changed",
								cell: (row) => first(row).note ?? "-",
							},
							{
								id: "before",
								header: "Before",
								cell: (row) => formatScore(row.before),
							},
							{
								id: "after",
								header: "After",
								cell: (row) => formatScore(row.after),
							},
						]}
						empty={<Box textAlign="center">No questions in this group</Box>}
					/>
					<ExpandableSection
						variant="container"
						headerText="Results by question"
						headerDescription="The reports that each question returned, in order."
					>
						<Table<Pair<QuestionScore>>
							variant="embedded"
							wrapLines
							contentDensity="compact"
							trackBy="key"
							items={all}
							columnDefinitions={[
								{
									id: "id",
									header: "ID",
									cell: (row) => row.key,
									width: 70,
								},
								{
									id: "question",
									header: "Question",
									cell: (row) => first(row).text,
									isRowHeader: true,
								},
								{
									id: "before",
									header: "Before",
									cell: (row) => describeReturned(row.before),
								},
								{
									id: "after",
									header: "After",
									cell: (row) => describeReturned(row.after),
								},
							]}
						/>
					</ExpandableSection>
				</SpaceBetween>
			)}
		</SpaceBetween>
	);
}
