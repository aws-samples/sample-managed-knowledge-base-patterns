import type { KnowledgeBaseState } from "./api/types";

const TIME_FORMAT = new Intl.DateTimeFormat("en-US", {
	dateStyle: "medium",
	timeStyle: "medium",
});

/** Format an ISO 8601 time in English, in the time zone of the browser. */
export function formatTime(time: string | null | undefined): string {
	if (!time) {
		return "-";
	}
	const date = new Date(time);
	return Number.isNaN(date.getTime()) ? time : TIME_FORMAT.format(date);
}

/** Describe the searchable fields in a sentence fragment. */
export function describeFields(names: string[]): string {
	return names.length > 0 ? names.join(", ") : "none";
}

/** The names of the fields that are searchable now, in the fixed order. */
export function searchableNames(state: KnowledgeBaseState): string[] {
	return state.fields
		.filter((field) => field.searchable)
		.map((field) => field.name);
}
