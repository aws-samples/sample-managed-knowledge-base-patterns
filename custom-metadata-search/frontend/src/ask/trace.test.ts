import { describe, expect, it } from "vitest";
import type { AskEvent } from "../api/sse";
import type { AskTraceEvent } from "../api/types";
import { applyAskEvent, EMPTY_ASK_STATE, searchCount } from "./trace";

function trace(
	step: string,
	status: string,
	extra: Partial<AskTraceEvent> = {},
): AskEvent {
	return {
		event: "trace",
		data: { step, status, message: "", queries: [], reportIds: [], ...extra },
	};
}

function replay(events: AskEvent[]) {
	return events.reduce(applyAskEvent, EMPTY_ASK_STATE);
}

describe("applyAskEvent", () => {
	it("keeps the trace steps in the order they arrived", () => {
		const state = replay([
			trace("Planning", "IN_PROGRESS"),
			trace("Planning", "SUCCEEDED", { queries: ["Mary Major reports"] }),
			trace("Retrieval", "IN_PROGRESS"),
			trace("Retrieval", "SUCCEEDED", {
				reportIds: ["report-37", "report-05"],
			}),
		]);

		expect(state.steps.map((step) => `${step.step} ${step.status}`)).toEqual([
			"Planning SUCCEEDED",
			"Retrieval SUCCEEDED",
		]);
		expect(state.steps[0].queries).toEqual(["Mary Major reports"]);
		expect(state.steps[1].reportIds).toEqual(["report-37", "report-05"]);
	});

	it("drops an IN_PROGRESS event that repeats the last step", () => {
		const state = replay([
			trace("Retrieval", "IN_PROGRESS", { message: "Searching" }),
			trace("Retrieval", "IN_PROGRESS", { message: "Searching" }),
			trace("Retrieval", "IN_PROGRESS", { message: "Searching" }),
		]);

		expect(state.steps).toHaveLength(1);
	});

	it("adds up the pieces of the answer, then replaces them with the final answer", () => {
		const streaming = replay([
			{ event: "text", data: { text: "Mary Major " } },
			{ event: "text", data: { text: "wrote five" } },
		]);
		expect(streaming.answer).toBe("Mary Major wrote five");
		expect(streaming.complete).toBe(false);

		const finished = applyAskEvent(streaming, {
			event: "result",
			data: {
				answer: "Mary Major wrote five reports.",
				citations: [
					{ reportId: "report-01", metadata: { author: "Mary Major" } },
				],
				departmentFilter: "Quality",
			},
		});
		expect(finished).toMatchObject({
			answer: "Mary Major wrote five reports.",
			citations: [
				{ reportId: "report-01", metadata: { author: "Mary Major" } },
			],
			departmentFilter: "Quality",
			complete: true,
		});
	});

	it("keeps the streamed answer when the result has an empty answer", () => {
		const state = replay([
			{ event: "text", data: { text: "Partial answer" } },
			{
				event: "result",
				data: { answer: "", citations: [], departmentFilter: null },
			},
		]);

		expect(state.answer).toBe("Partial answer");
		expect(state.complete).toBe(true);
	});

	it("records an error without losing what arrived before it", () => {
		const state = replay([
			trace("Retrieval", "SUCCEEDED"),
			{ event: "text", data: { text: "Partial" } },
			{ event: "error", data: { message: "The stream failed." } },
		]);

		expect(state).toMatchObject({
			answer: "Partial",
			error: "The stream failed.",
			complete: false,
		});
		expect(state.steps).toHaveLength(1);
	});

	it("doesn't change the state it is given", () => {
		const before = structuredClone(EMPTY_ASK_STATE);
		applyAskEvent(EMPTY_ASK_STATE, trace("Planning", "IN_PROGRESS"));

		expect(EMPTY_ASK_STATE).toEqual(before);
	});
});

describe("searchCount", () => {
	it("counts the first search and the planned searches that succeeded", () => {
		const state = replay([
			trace("SpeculativeRetrieval", "IN_PROGRESS"),
			trace("SpeculativeRetrieval", "SUCCEEDED"),
			trace("Planning", "SUCCEEDED"),
			trace("Retrieval", "IN_PROGRESS"),
			trace("Retrieval", "SUCCEEDED"),
			trace("Retrieval", "FAILED"),
			trace("Retrieval", "SUCCEEDED", { message: "second search" }),
		]);

		expect(searchCount(state.steps)).toBe(3);
		expect(searchCount([])).toBe(0);
	});

	it("is one for a question that the first search answers", () => {
		const state = replay([
			trace("SpeculativeRetrieval", "IN_PROGRESS"),
			trace("SpeculativeRetrieval", "SUCCEEDED"),
			trace("Planning", "IN_PROGRESS"),
			trace("Planning", "SUCCEEDED"),
		]);

		expect(searchCount(state.steps)).toBe(1);
	});
});

describe("finished steps", () => {
	it("take the place of their IN_PROGRESS rows", () => {
		const state = replay([
			trace("SpeculativeRetrieval", "IN_PROGRESS"),
			trace("SpeculativeRetrieval", "SUCCEEDED", { reportIds: ["report-02"] }),
			trace("Planning", "IN_PROGRESS"),
			trace("Planning", "SUCCEEDED", { queries: ["a", "b"] }),
		]);

		expect(state.steps.map((step) => [step.step, step.status])).toEqual([
			["SpeculativeRetrieval", "SUCCEEDED"],
			["Planning", "SUCCEEDED"],
		]);
		expect(state.steps[0].reportIds).toEqual(["report-02"]);
		expect(state.steps[1].queries).toEqual(["a", "b"]);
	});

	it("close the oldest open row when two searches run at once", () => {
		const state = replay([
			trace("Retrieval", "IN_PROGRESS", { message: "first" }),
			trace("Retrieval", "IN_PROGRESS", { message: "second" }),
			trace("Retrieval", "SUCCEEDED", { message: "done 1" }),
			trace("Retrieval", "FAILED", { message: "done 2" }),
		]);

		expect(state.steps.map((step) => [step.status, step.message])).toEqual([
			["SUCCEEDED", "done 1"],
			["FAILED", "done 2"],
		]);
	});

	it("are added when no row of the step is open", () => {
		const state = replay([
			trace("Planning", "SUCCEEDED"),
			trace("Planning", "SUCCEEDED", { message: "again" }),
		]);

		expect(state.steps).toHaveLength(2);
	});
});
