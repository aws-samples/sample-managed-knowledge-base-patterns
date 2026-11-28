import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import TextContent from "@cloudscape-design/components/text-content";
import Textarea from "@cloudscape-design/components/textarea";
import { useEffect, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { type Api, isAbort, messageOf } from "../api/client";
import type { AskCitation, AskTraceEvent } from "../api/types";
import {
	type AskState,
	applyAskEvent,
	EMPTY_ASK_STATE,
	searchCount,
} from "../ask/trace";
import { Status } from "./display";

const CELL_STYLE = {
	border: "1px solid #c6c6cd",
	padding: "4px 8px",
	textAlign: "left",
	verticalAlign: "top",
} as const;

/** Answers often hold a Markdown table. Give it borders and room to read. */
const ANSWER_COMPONENTS: Components = {
	table: ({ node: _node, ...props }) => (
		<table {...props} style={{ borderCollapse: "collapse", margin: "8px 0" }} />
	),
	th: ({ node: _node, ...props }) => <th {...props} style={CELL_STYLE} />,
	td: ({ node: _node, ...props }) => <td {...props} style={CELL_STYLE} />,
};

/** The question of the blog post's introduction. */
const DEFAULT_QUESTION =
	"Which reports did Mary Major write, and what did each one cover?";

function StepDetail({ step }: { step: AskTraceEvent }) {
	return (
		<SpaceBetween size="xxs">
			{step.message && <Box>{step.message}</Box>}
			{step.queries.map((query, index) => (
				<Box key={`${index}-${query}`} variant="small">
					Search: {query}
				</Box>
			))}
			{step.reportIds.length > 0 && (
				<Box variant="small">Returned: {step.reportIds.join(", ")}</Box>
			)}
		</SpaceBetween>
	);
}

/** Ask a question through agentic retrieval and watch the agent's steps. */
export function AskView({ api }: { api: Api }) {
	const [question, setQuestion] = useState(DEFAULT_QUESTION);
	const [state, setState] = useState<AskState | null>(null);
	const [running, setRunning] = useState(false);
	const controller = useRef<AbortController | null>(null);

	useEffect(() => () => controller.current?.abort(), []);

	async function ask() {
		const text = question.trim();
		if (!text || running) {
			return;
		}
		const abort = new AbortController();
		controller.current = abort;
		setState(EMPTY_ASK_STATE);
		setRunning(true);
		const update = (change: (current: AskState) => AskState) =>
			setState((current) => change(current ?? EMPTY_ASK_STATE));
		try {
			await api.ask(
				text,
				(event) => update((current) => applyAskEvent(current, event)),
				abort.signal,
			);
			// The stream closes after the result. Anything else is a cut connection.
			update((current) =>
				current.complete || current.error
					? current
					: {
							...current,
							error: "The stream ended before the answer was complete.",
						},
			);
		} catch (failure) {
			if (!isAbort(failure)) {
				update((current) => ({ ...current, error: messageOf(failure) }));
			}
		} finally {
			setRunning(false);
		}
	}

	const searches = state ? searchCount(state.steps) : 0;

	return (
		<SpaceBetween size="l">
			<Container
				header={
					<Header
						variant="h2"
						description="Sends the question to the AgenticRetrieveStream API. An agent plans searches, reads the results with their metadata, and writes an answer. Searchable fields apply to each of its searches."
					>
						Ask
					</Header>
				}
			>
				<SpaceBetween size="m">
					<FormField label="Question">
						<Textarea
							value={question}
							name="question"
							rows={2}
							ariaLabel="Question"
							disabled={running}
							onChange={({ detail }) => setQuestion(detail.value)}
						/>
					</FormField>
					<SpaceBetween direction="horizontal" size="xs">
						<Button
							variant="primary"
							loading={running}
							disabled={!question.trim()}
							onClick={() => void ask()}
						>
							Ask
						</Button>
						{running && (
							<Button onClick={() => controller.current?.abort()}>Stop</Button>
						)}
					</SpaceBetween>
				</SpaceBetween>
			</Container>

			{state?.error && (
				<Alert type="error" header="The question failed">
					{state.error}
				</Alert>
			)}

			{state && (
				<Table<AskTraceEvent>
					header={
						<Header
							variant="h3"
							counter={`(${searches} ${searches === 1 ? "search" : "searches"})`}
							description="What the agent did, in order. The first search uses your question as it is (SpeculativeRetrieval). Later searches use queries that the agent plans (Retrieval)."
						>
							Agent steps
						</Header>
					}
					wrapLines
					contentDensity="compact"
					items={state.steps}
					loading={running && state.steps.length === 0}
					loadingText="Waiting for the first step"
					columnDefinitions={[
						{
							id: "step",
							header: "Step",
							cell: (step) => step.step,
							isRowHeader: true,
						},
						{
							id: "status",
							header: "Status",
							cell: (step) => (
								// A step that the stream never closed isn't running anymore.
								<Status
									status={
										!running && step.status === "IN_PROGRESS"
											? "STOPPED"
											: step.status
									}
								/>
							),
						},
						{
							id: "detail",
							header: "Detail",
							cell: (step) => <StepDetail step={step} />,
						},
					]}
					empty={<Box textAlign="center">No steps</Box>}
				/>
			)}

			{state && (state.answer || running) && (
				<Container
					header={
						<Header
							variant="h3"
							description={
								state.departmentFilter
									? `Limited to reports from the ${state.departmentFilter} department.`
									: undefined
							}
						>
							Answer
						</Header>
					}
				>
					<SpaceBetween size="s">
						{state.answer ? (
							<TextContent>
								<Markdown remarkPlugins={[remarkGfm]} components={ANSWER_COMPONENTS}>
									{state.answer}
								</Markdown>
							</TextContent>
						) : (
							<StatusIndicator type="loading">
								Waiting for the answer
							</StatusIndicator>
						)}
						{running && state.answer && (
							<StatusIndicator type="loading">Writing</StatusIndicator>
						)}
					</SpaceBetween>
				</Container>
			)}

			{state?.complete && (
				<Table<AskCitation>
					header={
						<Header
							variant="h3"
							counter={`(${state.citations.length})`}
							description="The reports that the citations of the answer point to, with the metadata that came back with them."
						>
							Cited reports
						</Header>
					}
					wrapLines
					contentDensity="compact"
					items={state.citations}
					columnDefinitions={[
						{
							id: "report",
							header: "Report",
							cell: (item) => item.reportId,
							isRowHeader: true,
						},
						{
							id: "author",
							header: "Author",
							cell: (item) => item.metadata.author ?? "-",
						},
						{
							id: "model",
							header: "Product model",
							cell: (item) => item.metadata.product_model ?? "-",
						},
						{
							id: "projects",
							header: "Projects",
							cell: (item) => item.metadata.projects?.join(", ") ?? "-",
						},
						{
							id: "status",
							header: "Status",
							cell: (item) => item.metadata.status ?? "-",
						},
						{
							id: "department",
							header: "Department",
							cell: (item) => item.metadata.department ?? "-",
						},
					]}
					empty={<Box textAlign="center">The answer cites no report</Box>}
				/>
			)}
		</SpaceBetween>
	);
}
