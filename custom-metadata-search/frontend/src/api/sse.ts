import type {
	AskErrorEvent,
	AskResultEvent,
	AskTextEvent,
	AskTraceEvent,
} from "./types";

/** One server-sent event: its name and its data, before the data is parsed. */
export interface SseMessage {
	event: string;
	data: string;
}

/** An event of POST /api/ask with its parsed data. */
export type AskEvent =
	| { event: "trace"; data: AskTraceEvent }
	| { event: "text"; data: AskTextEvent }
	| { event: "result"; data: AskResultEvent }
	| { event: "error"; data: AskErrorEvent };

const ASK_EVENTS = new Set(["trace", "text", "result", "error"]);

/**
 * Incremental parser for server-sent events. An event is a block of
 * `event: <name>` and `data: <json>` lines that ends with a blank line.
 * Lines that start with a colon are heartbeats. Chunks can split a line
 * anywhere, and lines can end with LF, CRLF, or CR.
 */
export class SseParser {
	private buffer = "";
	private event = "";
	private data: string[] = [];

	/** Feed a chunk of the response body and return the complete events. */
	push(chunk: string): SseMessage[] {
		this.buffer += chunk;
		// A CR at the end can be the first half of a CRLF. Wait for the rest.
		const held = this.buffer.endsWith("\r") ? "\r" : "";
		const lines = this.buffer
			.slice(0, this.buffer.length - held.length)
			.split(/\r\n|\r|\n/);
		this.buffer = (lines.pop() ?? "") + held;
		return lines.flatMap((line) => this.readLine(line));
	}

	/** Return the event left when the stream ends without a blank line. */
	flush(): SseMessage[] {
		const rest = this.buffer.replace(/\r$/, "");
		this.buffer = "";
		return [...(rest ? this.readLine(rest) : []), ...this.readLine("")];
	}

	private readLine(line: string): SseMessage[] {
		if (line === "") {
			const message = { event: this.event || "message", data: this.data };
			this.event = "";
			this.data = [];
			return message.data.length > 0
				? [{ event: message.event, data: message.data.join("\n") }]
				: [];
		}
		if (line.startsWith(":")) {
			return [];
		}
		const colon = line.indexOf(":");
		const field = colon === -1 ? line : line.slice(0, colon);
		const rest = colon === -1 ? "" : line.slice(colon + 1);
		const value = rest.startsWith(" ") ? rest.slice(1) : rest;
		if (field === "event") {
			this.event = value;
		} else if (field === "data") {
			this.data.push(value);
		}
		return [];
	}
}

/** Parse the data of an /api/ask event. Returns null for anything else. */
export function toAskEvent(message: SseMessage): AskEvent | null {
	if (!ASK_EVENTS.has(message.event)) {
		return null;
	}
	try {
		const data: unknown = JSON.parse(message.data);
		if (typeof data !== "object" || data === null) {
			return null;
		}
		return { event: message.event, data } as AskEvent;
	} catch {
		return null;
	}
}

/**
 * Read a response body as server-sent events. Decodes UTF-8 as a stream, so
 * a chunk can end inside a multi-byte character.
 */
export async function readSse(
	body: ReadableStream<Uint8Array>,
	onMessage: (message: SseMessage) => void,
): Promise<void> {
	const parser = new SseParser();
	const decoder = new TextDecoder();
	const reader = body.getReader();
	try {
		for (;;) {
			const { done, value } = await reader.read();
			if (done) {
				break;
			}
			parser.push(decoder.decode(value, { stream: true })).forEach(onMessage);
		}
		parser.push(decoder.decode()).forEach(onMessage);
		parser.flush().forEach(onMessage);
	} finally {
		reader.releaseLock();
	}
}
