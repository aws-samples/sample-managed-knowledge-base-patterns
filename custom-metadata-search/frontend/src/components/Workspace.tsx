import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import Tabs from "@cloudscape-design/components/tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import { type Api, delay, isAbort, messageOf } from "../api/client";
import type { KnowledgeBaseState, Question } from "../api/types";
import { AskView } from "./AskView";
import { EvaluateView } from "./EvaluateView";
import { FieldsView } from "./FieldsView";
import { SearchView } from "./SearchView";
import { StatusPanel } from "./StatusPanel";

/** How often to read the status while the knowledge base is UPDATING. */
const UPDATE_POLL_MS = 2_000;
/** Stop waiting for an update after this long and let the user refresh. */
const UPDATE_TIMEOUT_MS = 300_000;
/** How often to read the status while a sync is running. */
const SYNC_POLL_MS = 15_000;

const SYNC_RUNNING = new Set(["STARTING", "IN_PROGRESS"]);

const TABS = [
	{ id: "search", label: "Search" },
	{ id: "fields", label: "Searchable fields" },
	{ id: "evaluate", label: "Evaluate" },
	{ id: "ask", label: "Ask" },
];

/** Everything a signed-in user sees: the status and the four tabs. */
export function Workspace({ api }: { api: Api }) {
	const [state, setState] = useState<KnowledgeBaseState | null>(null);
	const [questions, setQuestions] = useState<Question[]>([]);
	const [error, setError] = useState<string | null>(null);
	// True from the first render, because the status is read right away.
	const [refreshing, setRefreshing] = useState(true);
	const [tab, setTab] = useState("search");
	// True while applyFields polls, so the status isn't read twice as often.
	const applying = useRef(false);

	// Promise chains instead of await, so that every state change is visibly
	// asynchronous: the effects below never set state while they run.
	const refresh = useCallback(
		(signal?: AbortSignal) =>
			api
				.getKnowledgeBase(signal)
				.then((loaded) => {
					setState(loaded);
					setError(null);
				})
				.catch((failure: unknown) => {
					if (!isAbort(failure)) {
						setError(messageOf(failure));
					}
				})
				.finally(() => {
					if (!signal?.aborted) {
						setRefreshing(false);
					}
				}),
		[api],
	);

	const loadQuestions = useCallback(
		(signal?: AbortSignal) =>
			api
				.getQuestions(signal)
				.then((response) => setQuestions(response.questions))
				.catch((failure: unknown) => {
					if (!isAbort(failure)) {
						setError(messageOf(failure));
					}
				}),
		[api],
	);

	useEffect(() => {
		const abort = new AbortController();
		void refresh(abort.signal);
		void loadQuestions(abort.signal);
		return () => abort.abort();
	}, [refresh, loadQuestions]);

	// Follow an update or a sync that someone else started, or that was
	// running when the page loaded.
	const status = state?.status;
	const syncStatus = state?.lastSync?.status;
	useEffect(() => {
		const interval =
			status === "UPDATING"
				? UPDATE_POLL_MS
				: syncStatus && SYNC_RUNNING.has(syncStatus)
					? SYNC_POLL_MS
					: null;
		if (interval === null) {
			return;
		}
		const timer = window.setInterval(() => {
			if (!applying.current) {
				void refresh();
			}
		}, interval);
		return () => window.clearInterval(timer);
	}, [status, syncStatus, refresh]);

	/** Send the searchable fields and wait until the status leaves UPDATING. */
	const applyFields = useCallback(
		async (searchable: string[]): Promise<KnowledgeBaseState> => {
			applying.current = true;
			try {
				let latest = await api.setSearchableFields(searchable);
				setState(latest);
				const deadline = Date.now() + UPDATE_TIMEOUT_MS;
				while (latest.status === "UPDATING" && Date.now() < deadline) {
					await delay(UPDATE_POLL_MS);
					latest = await api.getKnowledgeBase();
					setState(latest);
				}
				return latest;
			} finally {
				applying.current = false;
			}
		},
		[api],
	);

	/** Read the status again because the user asked to. */
	function reload() {
		setRefreshing(true);
		void refresh();
		if (questions.length === 0) {
			void loadQuestions();
		}
	}

	if (!state) {
		return error ? (
			<Alert
				type="error"
				header="Couldn't read the knowledge base"
				action={<Button onClick={reload}>Try again</Button>}
			>
				{error}
			</Alert>
		) : (
			<Box textAlign="center" padding="xxl">
				<Spinner size="large" />
			</Box>
		);
	}

	return (
		<SpaceBetween size="l">
			<StatusPanel
				state={state}
				refreshing={refreshing}
				onRefresh={reload}
			/>
			{error && (
				<Alert
					type="error"
					header="A request failed"
					dismissible
					onDismiss={() => setError(null)}
				>
					{error}
				</Alert>
			)}
			<div>
				<Tabs
					activeTabId={tab}
					onChange={({ detail }) => setTab(detail.activeTabId)}
					tabs={TABS}
					ariaLabel="Views"
					disableContentPaddings
				/>
				{/* Every view stays mounted, so a search, a run, or an answer
				    isn't lost when the user looks at another tab. */}
				<Box margin={{ top: "l" }}>
					<div hidden={tab !== "search"}>
						<SearchView api={api} state={state} questions={questions} />
					</div>
					<div hidden={tab !== "fields"}>
						<FieldsView state={state} onApply={applyFields} />
					</div>
					<div hidden={tab !== "evaluate"}>
						<EvaluateView api={api} state={state} questions={questions} />
					</div>
					<div hidden={tab !== "ask"}>
						<AskView api={api} />
					</div>
				</Box>
			</div>
		</SpaceBetween>
	);
}
