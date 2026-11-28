import type { Question, QuestionGroup } from "../api/types";

/** The number of results that each question is scored on. */
export const TOP = 5;

export interface Score {
	/** Relevant reports among the top five results. */
	relevant: number;
	/** The most a question can score: five, or fewer if fewer reports are relevant. */
	possible: number;
}

/** The score of one question, as saved with a run. */
export interface QuestionScore extends Score {
	id: string;
	group: QuestionGroup;
	text: string;
	note?: string;
	expected: string[];
	/** The reports that the search returned, in order. */
	returned: string[];
}

/** One run of the question set, with the searchable fields at that time. */
export interface EvaluationRun {
	id: string;
	/** ISO 8601 time when the run started. */
	startedAt: string;
	searchableFields: string[];
	scores: QuestionScore[];
}

/** A row of the table by group: the totals of the questions of one group. */
export interface GroupRow extends Score {
	key: string;
	label: string;
	questions: number;
}

/** The groups that name an attribute, in the order of the blog post's table. */
const ATTRIBUTE_GROUPS: { group: QuestionGroup; label: string }[] = [
	{ group: "author", label: "Author" },
	{ group: "model", label: "Product model" },
	{ group: "project", label: "Project" },
	{ group: "status", label: "Status" },
	{ group: "combined", label: "Combination of attributes" },
];

/**
 * Count the relevant reports in the top five results of one question.
 *
 * @param expected The reports that are relevant to the question.
 * @param returned The reports that the search returned, in order.
 */
export function score(expected: string[], returned: string[]): Score {
	const relevant = new Set(expected);
	const found = new Set(
		returned.slice(0, TOP).filter((id) => relevant.has(id)),
	);
	return { relevant: found.size, possible: Math.min(TOP, relevant.size) };
}

/** Score a question of the set with the reports that its search returned. */
export function scoreQuestion(
	question: Question,
	returned: string[],
): QuestionScore {
	return {
		id: question.id,
		group: question.group,
		text: question.text,
		...(question.note ? { note: question.note } : {}),
		expected: question.expected,
		returned,
		...score(question.expected, returned),
	};
}

function total(key: string, label: string, scores: QuestionScore[]): GroupRow {
	return {
		key,
		label,
		questions: scores.length,
		relevant: scores.reduce((sum, item) => sum + item.relevant, 0),
		possible: scores.reduce((sum, item) => sum + item.possible, 0),
	};
}

/**
 * Add up the scores by group: one row for each group that names an
 * attribute, one for all of them together, and one for the control group.
 * The variant group has its own table, one row per question.
 */
export function summarizeGroups(scores: QuestionScore[]): GroupRow[] {
	const inGroup = (group: QuestionGroup) =>
		scores.filter((item) => item.group === group);
	const attributeScores = ATTRIBUTE_GROUPS.flatMap(({ group }) =>
		inGroup(group),
	);
	return [
		...ATTRIBUTE_GROUPS.map(({ group, label }) =>
			total(group, label, inGroup(group)),
		),
		total(
			"attributes",
			"All questions that name an attribute",
			attributeScores,
		),
		total(
			"control",
			"Control questions about report content",
			inGroup("control"),
		),
	];
}

/** Return the scores of the variant group, in the order of the question set. */
export function variantScores(scores: QuestionScore[]): QuestionScore[] {
	return scores.filter((item) => item.group === "variant");
}

/** Format a score the way the blog post's tables do, such as 4/5. */
export function formatScore(value: Score | undefined): string {
	return value ? `${value.relevant}/${value.possible}` : "-";
}

/**
 * Count the questions for which two runs returned the same reports, in any
 * order. Results can take a moment to settle after the searchable fields
 * change, so two runs that agree are the ones to record.
 *
 * @returns The number of questions that agree and the number that both runs have.
 */
export function agreement(
	a: QuestionScore[],
	b: QuestionScore[],
): { same: number; compared: number } {
	const other = new Map(b.map((item) => [item.id, item]));
	let same = 0;
	let compared = 0;
	for (const item of a) {
		const match = other.get(item.id);
		if (!match) {
			continue;
		}
		compared++;
		const reports = new Set(match.returned);
		if (
			new Set(item.returned).size === reports.size &&
			item.returned.every((id) => reports.has(id))
		) {
			same++;
		}
	}
	return { same, compared };
}
