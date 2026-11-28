import {
	type AgenticEvent,
	documentIdOf,
	reportId,
	reportMetadata,
} from "./knowledge-base.ts";
import type {
	AskCitation,
	AskErrorEvent,
	AskResultEvent,
	AskTextEvent,
	AskTraceEvent,
} from "./types.ts";

/** A server-sent event of POST /api/ask: its name and its JSON data. */
export type AskEvent =
	| { event: "trace"; data: AskTraceEvent }
	| { event: "text"; data: AskTextEvent }
	| { event: "result"; data: AskResultEvent }
	| { event: "error"; data: AskErrorEvent };

type Metadata = Record<string, unknown> | undefined;

/**
 * Turn one event of AgenticRetrieveStream into the event that the web app
 * reads, or undefined for an event it doesn't show.
 *
 * The server sends only what the screen needs: the steps of the agent, the
 * queries it planned, the reports each search returned, the answer, and the
 * reports the answer cites. The passages themselves stay on the server.
 *
 * @param event An event of the stream.
 * @param departmentFilter The filter that the server added for this user.
 */
export function toAskEvent(
	event: AgenticEvent,
	departmentFilter: string | null,
): AskEvent | undefined {
	if (event.traceEvent) {
		const attributes = event.traceEvent.attributes;
		const failures = (attributes?.failures ?? [])
			.map((failure) => failure.message)
			.filter(Boolean);
		return {
			event: "trace",
			data: {
				step: attributes?.step ?? "",
				status: attributes?.status ?? "",
				message: [attributes?.message, ...failures].filter(Boolean).join(" "),
				queries: (attributes?.actions ?? [])
					.map((action) => action.retrieve?.inputQuery?.text)
					.filter((text): text is string => Boolean(text)),
				reportIds: (attributes?.retrievalResponse ?? []).map((item) =>
					reportId(documentIdOf(item.metadata as Metadata)),
				),
			},
		};
	}
	if (event.responseEvent) {
		return { event: "text", data: { text: event.responseEvent.text ?? "" } };
	}
	if (event.result) {
		const results = event.result.results ?? [];
		const citations: AskCitation[] = [];
		for (const citation of event.result.generatedResponse?.citations ?? []) {
			for (const reference of citation.references ?? []) {
				const metadata = results[reference.resultIndex ?? -1]
					?.metadata as Metadata;
				const id = metadata ? reportId(documentIdOf(metadata)) : "";
				if (id && !citations.some((cited) => cited.reportId === id)) {
					citations.push({ reportId: id, metadata: reportMetadata(metadata) });
				}
			}
		}
		return {
			event: "result",
			data: {
				answer: event.result.generatedResponse?.answer ?? "",
				citations,
				departmentFilter,
			},
		};
	}
	return undefined;
}

/** Format one server-sent event. The data is a single line of JSON. */
export function formatSse(event: AskEvent): string {
	return `event: ${event.event}\ndata: ${JSON.stringify(event.data)}\n\n`;
}

/**
 * A comment line, which clients ignore. Sent while the agent works, so that
 * CloudFront doesn't close a connection that is quiet for too long.
 */
export const SSE_HEARTBEAT = ": ping\n\n";
