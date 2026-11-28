import { describe, expect, it } from "vitest";
import type { EvaluationRun } from "./scoring";
import { addRun, MAX_RUNS, parseRuns } from "./storage";

function run(id: string): EvaluationRun {
	return {
		id,
		startedAt: "2026-01-01T00:00:00.000Z",
		searchableFields: ["author"],
		scores: [],
	};
}

describe("parseRuns", () => {
	it("returns the saved runs", () => {
		const runs = [run("b"), run("a")];

		expect(parseRuns(JSON.stringify(runs))).toEqual(runs);
	});

	it("returns no runs when nothing is saved or the data is unreadable", () => {
		expect(parseRuns(null)).toEqual([]);
		expect(parseRuns("")).toEqual([]);
		expect(parseRuns("not json")).toEqual([]);
		expect(parseRuns('{"id":"a"}')).toEqual([]);
	});

	it("drops entries that aren't runs", () => {
		const saved = JSON.stringify([run("a"), null, 3, { id: "b" }]);

		expect(parseRuns(saved)).toEqual([run("a")]);
	});
});

describe("addRun", () => {
	it("puts the new run first", () => {
		expect(addRun([run("a")], run("b")).map((item) => item.id)).toEqual([
			"b",
			"a",
		]);
	});

	it("drops the oldest runs beyond the limit", () => {
		const runs = Array.from({ length: MAX_RUNS }, (_, index) =>
			run(`old-${index}`),
		);
		const updated = addRun(runs, run("new"));

		expect(updated).toHaveLength(MAX_RUNS);
		expect(updated[0].id).toBe("new");
		expect(updated.at(-1)?.id).toBe(`old-${MAX_RUNS - 2}`);
	});
});
