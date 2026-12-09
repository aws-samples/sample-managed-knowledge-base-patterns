import { describe, expect, it } from "vitest";
// The same cases check the scoring of scripts/common.py, through pytest.
import fixture from "../../../tests/fixtures/scoring.json";
import type { Question, QuestionGroup } from "../api/types";
import {
	agreement,
	formatScore,
	type QuestionScore,
	score,
	scoreQuestion,
	summarizeGroups,
	variantScores,
} from "./scoring";

function scored(
	id: string,
	group: QuestionGroup,
	relevant: number,
	possible: number,
): QuestionScore {
	return {
		id,
		group,
		text: `question ${id}`,
		expected: [],
		returned: [],
		relevant,
		possible,
	};
}

describe("score", () => {
	it("has cases to check", () => {
		expect(fixture.scores.length).toBeGreaterThan(0);
	});

	it.each(fixture.scores)("$name", (item) => {
		expect(score(item.expected, item.returned)).toEqual({
			relevant: item.relevant,
			possible: item.possible,
		});
	});

	it("counts only the top five results", () => {
		expect(
			score(["report-06"], ["a", "b", "c", "d", "e", "report-06"]),
		).toEqual({ relevant: 0, possible: 1 });
	});
});

describe("scoreQuestion", () => {
	const question: Question = {
		id: "V01",
		group: "variant",
		text: "reports written by mary major",
		note: "Lowercase",
		expected: ["report-01", "report-02"],
	};

	it("keeps the question, the returned reports, and the score together", () => {
		expect(scoreQuestion(question, ["report-37", "report-02"])).toEqual({
			id: "V01",
			group: "variant",
			text: "reports written by mary major",
			note: "Lowercase",
			expected: ["report-01", "report-02"],
			returned: ["report-37", "report-02"],
			relevant: 1,
			possible: 2,
		});
	});

	it("leaves out the note of a question that has none", () => {
		const { note: _note, ...withoutNote } = question;

		expect(scoreQuestion(withoutNote, [])).not.toHaveProperty("note");
	});
});

describe("summarizeGroups", () => {
	const scores = [
		scored("Q01", "author", 4, 5),
		scored("Q02", "author", 5, 5),
		scored("Q04", "model", 4, 5),
		scored("Q07", "project", 5, 5),
		scored("Q10", "status", 5, 5),
		scored("Q13", "combined", 1, 1),
		scored("Q14", "combined", 4, 4),
		scored("C01", "control", 1, 1),
		scored("C02", "control", 0, 1),
		scored("V01", "variant", 4, 5),
	];

	it("adds up each group in the order of the blog post's table", () => {
		expect(summarizeGroups(scores)).toEqual([
			{
				key: "author",
				label: "Author",
				questions: 2,
				relevant: 9,
				possible: 10,
			},
			{
				key: "model",
				label: "Product model",
				questions: 1,
				relevant: 4,
				possible: 5,
			},
			{
				key: "project",
				label: "Project",
				questions: 1,
				relevant: 5,
				possible: 5,
			},
			{
				key: "status",
				label: "Status",
				questions: 1,
				relevant: 5,
				possible: 5,
			},
			{
				key: "combined",
				label: "Combination of attributes",
				questions: 2,
				relevant: 5,
				possible: 5,
			},
			{
				key: "attributes",
				label: "All questions that name an attribute",
				questions: 7,
				relevant: 28,
				possible: 30,
			},
			{
				key: "control",
				label: "Control questions about report content",
				questions: 2,
				relevant: 1,
				possible: 2,
			},
		]);
	});

	it("leaves the variant questions out of every total", () => {
		const withoutVariants = scores.filter((item) => item.group !== "variant");

		expect(summarizeGroups(scores)).toEqual(summarizeGroups(withoutVariants));
	});

	it("returns every row with zeros when there are no scores", () => {
		const rows = summarizeGroups([]);

		expect(rows).toHaveLength(7);
		for (const row of rows) {
			expect(row).toMatchObject({ questions: 0, relevant: 0, possible: 0 });
		}
	});
});

describe("variantScores", () => {
	it("returns only the variant questions, in order", () => {
		const scores = [
			scored("Q01", "author", 4, 5),
			scored("V02", "variant", 4, 5),
			scored("C01", "control", 1, 1),
			scored("V01", "variant", 0, 5),
		];

		expect(variantScores(scores).map((item) => item.id)).toEqual([
			"V02",
			"V01",
		]);
	});
});

describe("formatScore", () => {
	it("writes relevant over possible, and a hyphen when there is no score", () => {
		expect(formatScore({ relevant: 4, possible: 5 })).toBe("4/5");
		expect(formatScore(undefined)).toBe("-");
	});
});

describe("agreement", () => {
	function returned(id: string, reports: string[]): QuestionScore {
		return { ...scored(id, "author", 0, 5), returned: reports };
	}

	it("counts the questions with the same reports, in any order", () => {
		const first = [
			returned("Q01", ["report-37", "report-05", "report-03"]),
			returned("Q02", ["report-11", "report-12"]),
			returned("Q03", ["report-26"]),
		];
		const second = [
			returned("Q01", ["report-05", "report-03", "report-37"]),
			returned("Q02", ["report-11", "report-13"]),
			returned("Q03", ["report-26", "report-27"]),
		];

		expect(agreement(first, second)).toEqual({ same: 1, compared: 3 });
		expect(agreement(first, first)).toEqual({ same: 3, compared: 3 });
	});

	it("compares only the questions that both runs have", () => {
		const first = [returned("Q01", ["report-01"]), returned("Q02", [])];
		const second = [returned("Q02", []), returned("Q09", ["report-08"])];

		expect(agreement(first, second)).toEqual({ same: 1, compared: 1 });
		expect(agreement(first, [])).toEqual({ same: 0, compared: 0 });
	});
});
