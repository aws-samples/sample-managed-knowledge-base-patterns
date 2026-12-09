import { describe, expect, it } from "vitest";
import { readSse, type SseMessage, SseParser, toAskEvent } from "./sse";

function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
	return new ReadableStream({
		start(controller) {
			for (const chunk of chunks) {
				controller.enqueue(chunk);
			}
			controller.close();
		},
	});
}

describe("SseParser", () => {
	it("returns an event when its blank line arrives", () => {
		const parser = new SseParser();

		expect(parser.push('event: text\ndata: {"text":"Hello"}\n')).toEqual([]);
		expect(parser.push("\n")).toEqual([
			{ event: "text", data: '{"text":"Hello"}' },
		]);
	});

	it("parses events split anywhere across chunks", () => {
		const whole =
			'event: trace\ndata: {"step":"Retrieval"}\n\nevent: text\ndata: {"text":"Hi"}\n\n';
		for (let cut = 0; cut <= whole.length; cut++) {
			const parser = new SseParser();
			const events = [
				...parser.push(whole.slice(0, cut)),
				...parser.push(whole.slice(cut)),
				...parser.flush(),
			];
			expect(events).toEqual([
				{ event: "trace", data: '{"step":"Retrieval"}' },
				{ event: "text", data: '{"text":"Hi"}' },
			]);
		}
	});

	it("ignores heartbeats, between events and inside one", () => {
		const parser = new SseParser();

		expect(
			parser.push(
				': ping\n\n: ping\n\nevent: text\n: ping\ndata: {"text":"a"}\n\n: ping\n\n',
			),
		).toEqual([{ event: "text", data: '{"text":"a"}' }]);
	});

	it("accepts CRLF line endings, also when a chunk ends between CR and LF", () => {
		const parser = new SseParser();

		expect(parser.push('event: text\r\ndata: {"text":"a"}\r')).toEqual([]);
		expect(parser.push("\n\r")).toEqual([]);
		expect(parser.push('\nevent: text\r\ndata: {"text":"b"}\r\n\r\n')).toEqual([
			{ event: "text", data: '{"text":"a"}' },
			{ event: "text", data: '{"text":"b"}' },
		]);
	});

	it("returns a trailing event without a blank line on flush", () => {
		const parser = new SseParser();

		expect(parser.push('event: error\ndata: {"message":"failed"}')).toEqual([]);
		expect(parser.flush()).toEqual([
			{ event: "error", data: '{"message":"failed"}' },
		]);
		expect(parser.flush()).toEqual([]);
	});

	it("joins several data lines and accepts a field without a space", () => {
		const parser = new SseParser();

		expect(parser.push("event:text\ndata:first\ndata: second\n\n")).toEqual([
			{ event: "text", data: "first\nsecond" },
		]);
	});

	it("names an event without an event field message and skips empty blocks", () => {
		const parser = new SseParser();

		expect(parser.push("data: 1\n\n\n\nevent: text\n\nid: 7\n\n")).toEqual([
			{ event: "message", data: "1" },
		]);
	});
});

describe("toAskEvent", () => {
	it("parses the data of the four event names", () => {
		expect(toAskEvent({ event: "text", data: '{"text":"Hi"}' })).toEqual({
			event: "text",
			data: { text: "Hi" },
		});
		expect(
			toAskEvent({ event: "error", data: '{"message":"failed"}' }),
		).toEqual({ event: "error", data: { message: "failed" } });
	});

	it("returns null for other names, invalid JSON, and data that isn't an object", () => {
		expect(toAskEvent({ event: "message", data: "{}" })).toBeNull();
		expect(toAskEvent({ event: "text", data: "not json" })).toBeNull();
		expect(toAskEvent({ event: "text", data: '"text"' })).toBeNull();
		expect(toAskEvent({ event: "text", data: "null" })).toBeNull();
	});
});

describe("readSse", () => {
	it("decodes a multi-byte character that is split across chunks", async () => {
		// U+00E9 takes two bytes in UTF-8, and U+20AC (the euro sign) takes three.
		const data = '{"text":"caf\u00e9 \u20ac5"}';
		const text = `event: text\ndata: ${data}\n\n`;
		const bytes = new TextEncoder().encode(text);
		for (let cut = 0; cut <= bytes.length; cut++) {
			const messages: SseMessage[] = [];
			await readSse(
				streamOf([bytes.slice(0, cut), bytes.slice(cut)]),
				(message) => messages.push(message),
			);
			expect(messages).toEqual([{ event: "text", data }]);
		}
	});

	it("returns the last event when the stream closes without a blank line", async () => {
		const messages: SseMessage[] = [];
		await readSse(
			streamOf([
				new TextEncoder().encode(
					': ping\n\nevent: result\ndata: {"answer":"Done"}',
				),
			]),
			(message) => messages.push(message),
		);

		expect(messages).toEqual([{ event: "result", data: '{"answer":"Done"}' }]);
	});

	it("returns nothing for an empty stream", async () => {
		const messages: SseMessage[] = [];
		await readSse(streamOf([]), (message) => messages.push(message));

		expect(messages).toEqual([]);
	});
});
