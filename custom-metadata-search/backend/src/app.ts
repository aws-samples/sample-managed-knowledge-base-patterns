import { Hono } from "hono";
import { stream } from "hono/streaming";
import { formatSse, SSE_HEARTBEAT, toAskEvent } from "./ask.ts";
import {
	type AuthVariables,
	requireAdmin,
	requireUser,
	type TokenVerifier,
} from "./auth.ts";
import { DepartmentRequiredError, filterFor } from "./filters.ts";
import {
	InvalidRequestError,
	type KnowledgeBaseService,
} from "./knowledge-base.ts";
import type {
	KnowledgeBaseState,
	Question,
	QuestionsResponse,
	SearchResponse,
} from "./types.ts";

export interface AppOptions {
	readonly knowledgeBase: KnowledgeBaseService;
	/** Returns the verifier of ID tokens. Called for each request. */
	readonly verifier: () => Promise<TokenVerifier>;
	/** The labeled questions of data/questions.json. */
	readonly questions: Question[];
	/** Milliseconds between heartbeats of POST /api/ask. */
	readonly heartbeatMs?: number;
}

/** Longest query or question that the API accepts, in characters. */
export const MAX_TEXT_LENGTH = 1000;

const DEFAULT_HEARTBEAT_MS = 15_000;

/**
 * AWS errors that the caller can act on, with the HTTP status and the message
 * to answer. The message is written here, because the message of an AWS
 * error can include ARNs and other details of the account.
 */
const AWS_ERRORS: Record<
	string,
	{ status: 400 | 409 | 429; message: string }
> = {
	ValidationException: {
		status: 400,
		message:
			"Amazon Bedrock rejected the request. See the logs of the web function.",
	},
	ConflictException: {
		status: 409,
		message:
			"The knowledge base is busy, for example with another update. Try again when its status is ACTIVE.",
	},
	ThrottlingException: {
		status: 429,
		message: "Too many requests. Try again in a moment.",
	},
};

/** Read a text field of a JSON body, or fail with a message for the caller. */
function textField(body: unknown, name: string): string {
	const value = (body as Record<string, unknown> | null)?.[name];
	if (typeof value !== "string" || value.trim() === "") {
		throw new InvalidRequestError(
			`"${name}" must be a string that isn't empty.`,
		);
	}
	if (value.length > MAX_TEXT_LENGTH) {
		throw new InvalidRequestError(
			`"${name}" must be ${MAX_TEXT_LENGTH} characters or fewer.`,
		);
	}
	return value.trim();
}

/** Parse the JSON body of a request, or fail with a message for the caller. */
async function jsonBody(request: Request): Promise<unknown> {
	try {
		return await request.json();
	} catch {
		throw new InvalidRequestError("The body must be JSON.");
	}
}

/**
 * The API of the web app. Every route is under /api, which is the path that
 * the CloudFront distribution sends to this server, and every route
 * requires a valid ID token.
 */
export function createApp(options: AppOptions) {
	const { knowledgeBase, questions } = options;
	const app = new Hono<{ Variables: AuthVariables }>();

	app.use("/api/*", async (c, next) => {
		const started = Date.now();
		await next();
		// The cache key of CloudFront includes the Authorization header, and
		// this header keeps CloudFront and browsers from caching at all.
		c.header("Cache-Control", "no-store");
		// One line per request, without the token, the user, or the text of
		// the query. For a streamed answer, the time is until the stream starts.
		console.log(
			JSON.stringify({
				method: c.req.method,
				path: c.req.path,
				status: c.res.status,
				ms: Date.now() - started,
			}),
		);
	});
	app.use("/api/*", requireUser(options.verifier));

	app.get("/api/knowledge-base", async (c) => {
		const state: KnowledgeBaseState = {
			...(await knowledgeBase.getState()),
			user: c.get("user"),
		};
		return c.json(state);
	});

	app.put("/api/searchable-fields", requireAdmin, async (c) => {
		const body = (await jsonBody(c.req.raw)) as { searchable?: unknown } | null;
		const searchable = body?.searchable;
		if (
			!Array.isArray(searchable) ||
			!searchable.every((name) => typeof name === "string")
		) {
			throw new InvalidRequestError(
				'"searchable" must be a list of field names.',
			);
		}
		const state: KnowledgeBaseState = {
			...(await knowledgeBase.setSearchableFields([...new Set(searchable)])),
			user: c.get("user"),
		};
		return c.json(state);
	});

	app.post("/api/search", async (c) => {
		// The filter comes from the user's verified claims, never from the body.
		const filter = filterFor(c.get("user"));
		const query = textField(await jsonBody(c.req.raw), "query");
		const response: SearchResponse = {
			query,
			departmentFilter: filter?.equals.value ?? null,
			results: await knowledgeBase.search(query, filter),
		};
		return c.json(response);
	});

	app.get("/api/questions", (c) => {
		const response: QuestionsResponse = { questions };
		return c.json(response);
	});

	app.post("/api/ask", async (c) => {
		const filter = filterFor(c.get("user"));
		const question = textField(await jsonBody(c.req.raw), "question");
		const abort = new AbortController();
		// Start the request before the response, so that an error such as a
		// missing permission is still a JSON response with a status code.
		const events = await knowledgeBase.ask(question, filter, abort.signal);

		c.header("Content-Type", "text/event-stream");
		c.header("X-Accel-Buffering", "no");
		return stream(c, async (output) => {
			output.onAbort(() => abort.abort());
			const heartbeat = setInterval(() => {
				void output.write(SSE_HEARTBEAT);
			}, options.heartbeatMs ?? DEFAULT_HEARTBEAT_MS);
			try {
				for await (const event of events) {
					const askEvent = toAskEvent(event, filter?.equals.value ?? null);
					if (askEvent) {
						await output.write(formatSse(askEvent));
					}
				}
			} catch (error) {
				if (!abort.signal.aborted) {
					console.error("AgenticRetrieveStream failed:", error);
					await output.write(
						formatSse({
							event: "error",
							data: { message: "The answer stopped before it was complete." },
						}),
					);
				}
			} finally {
				clearInterval(heartbeat);
			}
		});
	});

	app.notFound((c) => c.json({ message: "Not found." }, 404));

	app.onError((error, c) => {
		c.header("Cache-Control", "no-store");
		if (error instanceof DepartmentRequiredError) {
			return c.json(
				{ message: "A department is required to search or ask questions." },
				403,
			);
		}
		if (error instanceof InvalidRequestError) {
			return c.json({ message: error.message }, 400);
		}
		const known = Object.hasOwn(AWS_ERRORS, error.name)
			? AWS_ERRORS[error.name]
			: undefined;
		if (known) {
			// The caller gets the status and a fixed message. The details of
			// the AWS error go to the log group only.
			console.warn(`${c.req.method} ${c.req.path} failed:`, error);
			return c.json({ message: known.message }, known.status);
		}
		console.error(`${c.req.method} ${c.req.path} failed:`, error);
		return c.json(
			{ message: "The request failed. See the logs of the web function." },
			500,
		);
	});

	return app;
}
