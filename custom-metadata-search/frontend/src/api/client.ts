import { type AskEvent, readSse, toAskEvent } from "./sse";
import type {
	AskRequest,
	ErrorResponse,
	KnowledgeBaseState,
	QuestionsResponse,
	SearchableFieldsRequest,
	SearchRequest,
	SearchResponse,
} from "./types";

/** A response of the API with a status outside 200 to 299. */
export class ApiError extends Error {
	readonly status: number;

	constructor(status: number, message: string) {
		super(message);
		this.name = "ApiError";
		this.status = status;
	}
}

export interface ApiOptions {
	/** Return the ID token of the signed-in user, renewing it if it expired. */
	getIdToken: () => Promise<string>;
	/** Called when the API answers 401, before the error is thrown. */
	onUnauthorized: () => void;
}

/** The routes of the backend. They are on the origin that serves the app. */
export interface Api {
	getKnowledgeBase(signal?: AbortSignal): Promise<KnowledgeBaseState>;
	setSearchableFields(searchable: string[]): Promise<KnowledgeBaseState>;
	search(query: string, signal?: AbortSignal): Promise<SearchResponse>;
	getQuestions(signal?: AbortSignal): Promise<QuestionsResponse>;
	/** Ask through agentic retrieval. Resolves when the stream ends. */
	ask(
		question: string,
		onEvent: (event: AskEvent) => void,
		signal?: AbortSignal,
	): Promise<void>;
}

/** Read the message of an error response, which is JSON for the API's own errors. */
async function errorMessage(response: Response): Promise<string> {
	const text = await response.text().catch(() => "");
	try {
		const body = JSON.parse(text) as Partial<ErrorResponse>;
		if (typeof body.message === "string" && body.message) {
			return body.message;
		}
	} catch {
		// CloudFront and Lambda answer with HTML or plain text.
	}
	return `The request failed with HTTP ${response.status}.`;
}

export function createApi(options: ApiOptions): Api {
	async function request(
		method: string,
		path: string,
		body?: unknown,
		signal?: AbortSignal,
		accept = "application/json",
	): Promise<Response> {
		// The backend reads the user's groups and department from the ID token.
		const token = await options.getIdToken();
		const response = await fetch(path, {
			method,
			headers: {
				Accept: accept,
				Authorization: `Bearer ${token}`,
				...(body === undefined ? {} : { "Content-Type": "application/json" }),
			},
			body: body === undefined ? undefined : JSON.stringify(body),
			cache: "no-store",
			signal,
		});
		if (!response.ok) {
			const message = await errorMessage(response);
			if (response.status === 401) {
				options.onUnauthorized();
			}
			throw new ApiError(response.status, message);
		}
		return response;
	}

	async function json<T>(
		method: string,
		path: string,
		body?: unknown,
		signal?: AbortSignal,
	): Promise<T> {
		const response = await request(method, path, body, signal);
		return (await response.json()) as T;
	}

	return {
		getKnowledgeBase: (signal) =>
			json("GET", "/api/knowledge-base", undefined, signal),
		setSearchableFields: (searchable) =>
			json("PUT", "/api/searchable-fields", {
				searchable,
			} satisfies SearchableFieldsRequest),
		search: (query, signal) =>
			json("POST", "/api/search", { query } satisfies SearchRequest, signal),
		getQuestions: (signal) => json("GET", "/api/questions", undefined, signal),
		async ask(question, onEvent, signal) {
			const response = await request(
				"POST",
				"/api/ask",
				{ question } satisfies AskRequest,
				signal,
				"text/event-stream",
			);
			if (!response.body) {
				throw new ApiError(response.status, "The response has no body.");
			}
			// EventSource can't send the Authorization header, so read the body.
			await readSse(response.body, (message) => {
				const event = toAskEvent(message);
				if (event) {
					onEvent(event);
				}
			});
		},
	};
}

/** Wait, or reject with the signal's reason if it is aborted first. */
export function delay(ms: number, signal?: AbortSignal): Promise<void> {
	return new Promise((resolve, reject) => {
		if (signal?.aborted) {
			reject(signal.reason);
			return;
		}
		const timer = window.setTimeout(() => {
			signal?.removeEventListener("abort", onAbort);
			resolve();
		}, ms);
		function onAbort() {
			window.clearTimeout(timer);
			reject(signal?.reason);
		}
		signal?.addEventListener("abort", onAbort, { once: true });
	});
}

/** Return the message of an error, for an alert. */
export function messageOf(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

/** True when a request stopped because its signal was aborted. */
export function isAbort(error: unknown): boolean {
	return error instanceof DOMException && error.name === "AbortError";
}
