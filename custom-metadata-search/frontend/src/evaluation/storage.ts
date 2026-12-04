import type { EvaluationRun } from "./scoring";

const STORAGE_KEY = "custom-metadata-search.evaluation-runs";
/** Keep the latest runs only, so the saved data stays small. */
export const MAX_RUNS = 10;

function isRun(value: unknown): value is EvaluationRun {
	if (typeof value !== "object" || value === null) {
		return false;
	}
	const run = value as Partial<EvaluationRun>;
	return (
		typeof run.id === "string" &&
		typeof run.startedAt === "string" &&
		Array.isArray(run.searchableFields) &&
		Array.isArray(run.scores)
	);
}

/** Parse the saved runs, newest first. Anything unreadable counts as no runs. */
export function parseRuns(saved: string | null): EvaluationRun[] {
	if (!saved) {
		return [];
	}
	try {
		const runs: unknown = JSON.parse(saved);
		return Array.isArray(runs) ? runs.filter(isRun) : [];
	} catch {
		return [];
	}
}

/** Put a new run first and drop the oldest runs beyond the limit. */
export function addRun(
	runs: EvaluationRun[],
	run: EvaluationRun,
): EvaluationRun[] {
	return [run, ...runs].slice(0, MAX_RUNS);
}

/** Read the runs that this browser saved. */
export function loadRuns(): EvaluationRun[] {
	try {
		return parseRuns(window.localStorage.getItem(STORAGE_KEY));
	} catch {
		// Storage can be turned off. The runs then last until the page reloads.
		return [];
	}
}

/** Save the runs in this browser. They never leave it. */
export function saveRuns(runs: EvaluationRun[]): void {
	try {
		if (runs.length === 0) {
			window.localStorage.removeItem(STORAGE_KEY);
		} else {
			window.localStorage.setItem(STORAGE_KEY, JSON.stringify(runs));
		}
	} catch {
		// Storage can be full or turned off. Keep the runs in memory only.
	}
}
