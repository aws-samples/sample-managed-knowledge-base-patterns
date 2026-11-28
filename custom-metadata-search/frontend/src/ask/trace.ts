import type { AskEvent } from "../api/sse";
import type { AskCitation, AskTraceEvent } from "../api/types";

/** What the Ask view shows for one question. */
export interface AskState {
	/** The trace steps, in the order they arrived. */
	steps: AskTraceEvent[];
	/** The answer so far, and the final answer once the result arrives. */
	answer: string;
	citations: AskCitation[];
	/** The department filter that the server added for this user, if any. */
	departmentFilter: string | null;
	error: string | null;
	/** True once the result arrived. */
	complete: boolean;
}

export const EMPTY_ASK_STATE: AskState = {
	steps: [],
	answer: "",
	citations: [],
	departmentFilter: null,
	error: null,
	complete: false,
};

function sameStep(a: AskTraceEvent, b: AskTraceEvent): boolean {
	return a.step === b.step && a.status === b.status && a.message === b.message;
}

/** Return the state after one event of the stream. */
export function applyAskEvent(state: AskState, event: AskEvent): AskState {
	switch (event.event) {
		case "trace": {
			const last = state.steps.at(-1);
			// A long step repeats its IN_PROGRESS event as a progress signal.
			if (
				last &&
				event.data.status === "IN_PROGRESS" &&
				sameStep(last, event.data)
			) {
				return state;
			}
			if (event.data.status !== "IN_PROGRESS") {
				// A step that finished takes the place of its IN_PROGRESS row. Two
				// searches can run at once, so the oldest open row is the one.
				const open = state.steps.findIndex(
					(step) =>
						step.step === event.data.step && step.status === "IN_PROGRESS",
				);
				if (open !== -1) {
					return { ...state, steps: state.steps.with(open, event.data) };
				}
			}
			return { ...state, steps: [...state.steps, event.data] };
		}
		case "text":
			return { ...state, answer: state.answer + event.data.text };
		case "result":
			return {
				...state,
				// The final answer replaces the pieces that were streamed.
				answer: event.data.answer || state.answer,
				citations: event.data.citations ?? [],
				departmentFilter: event.data.departmentFilter ?? null,
				complete: true,
			};
		case "error":
			return { ...state, error: event.data.message };
	}
}

/**
 * The steps in which the agent searches the knowledge base. The first search
 * uses the question as it is (SpeculativeRetrieval). Later ones use queries
 * that the agent plans (Retrieval).
 */
const SEARCH_STEPS = new Set(["SpeculativeRetrieval", "Retrieval"]);

/** Count the searches that the agent ran: the search steps that succeeded. */
export function searchCount(steps: AskTraceEvent[]): number {
	return steps.filter(
		(step) => SEARCH_STEPS.has(step.step) && step.status === "SUCCEEDED",
	).length;
}
