import {
	type BedrockAgentClient,
	GetKnowledgeBaseCommand,
	ListIngestionJobsCommand,
	type MetadataConfiguration,
	UpdateKnowledgeBaseCommand,
} from "@aws-sdk/client-bedrock-agent";
import {
	AgenticRetrieveStreamCommand,
	type AgenticRetrieveStreamResponseOutput,
	type BedrockAgentRuntimeClient,
	RetrieveCommand,
} from "@aws-sdk/client-bedrock-agent-runtime";
import type { MetadataFilter } from "./filters.ts";
import type {
	FieldState,
	FieldType,
	KnowledgeBaseState,
	ReportMetadata,
	SearchResult,
	SyncSummary,
} from "./types.ts";

/**
 * The metadata attributes of the sample reports, with their types. The web
 * app can make only these fields searchable, and only with these types: the
 * type of a field can't be changed once it's set.
 */
export const FIELDS: Readonly<Record<string, FieldType>> = {
	author: "STRING",
	product_model: "STRING",
	projects: "STRING_LIST",
	status: "STRING",
	department: "STRING",
	doc_id: "STRING",
};

/** Each search returns this many results. */
export const TOP = 5;

/** The knowledge base without the user, which the route adds. */
export type KnowledgeBaseSnapshot = Omit<KnowledgeBaseState, "user">;

/** An event of an agentic retrieval, as the AWS SDK returns it. */
export type AgenticEvent = AgenticRetrieveStreamResponseOutput;

/** What the routes need from Amazon Bedrock. Tests replace it with a fake. */
export interface KnowledgeBaseService {
	getState(): Promise<KnowledgeBaseSnapshot>;
	/** Make exactly these fields searchable. Returns the state right after. */
	setSearchableFields(names: string[]): Promise<KnowledgeBaseSnapshot>;
	search(query: string, filter?: MetadataFilter): Promise<SearchResult[]>;
	ask(
		question: string,
		filter: MetadataFilter | undefined,
		signal: AbortSignal,
	): Promise<AsyncIterable<AgenticEvent>>;
}

/** Thrown for input that the caller can fix. The route answers 400. */
export class InvalidRequestError extends Error {}

/**
 * Return the report that a document ID names. Retrieve returns the S3 URI
 * of a document, such as s3://amzn-s3-demo-bucket/reports/report-02.txt, and
 * the questions name reports by file name without the extension.
 */
export function reportId(documentId: string): string {
	const name = documentId.slice(documentId.lastIndexOf("/") + 1);
	const dot = name.lastIndexOf(".");
	return dot > 0 ? name.slice(0, dot) : name;
}

/** Pick the attributes of the sample from the metadata of a result. */
export function reportMetadata(
	metadata: Record<string, unknown> | undefined,
): ReportMetadata {
	const text = (key: string): string | undefined => {
		const value = metadata?.[key];
		return typeof value === "string" ? value : undefined;
	};
	const projects = metadata?.projects;
	return {
		author: text("author"),
		product_model: text("product_model"),
		projects: Array.isArray(projects)
			? projects.filter((value) => typeof value === "string")
			: typeof projects === "string"
				? [projects]
				: undefined,
		status: text("status"),
		department: text("department"),
		doc_id: text("doc_id"),
	};
}

/** Return the document that a result of an agentic retrieval came from. */
export function documentIdOf(
	metadata: Record<string, unknown> | undefined,
): string {
	const source = metadata?._document_id ?? metadata?._source_uri;
	return typeof source === "string" ? source : "";
}

/**
 * Return the list to send to UpdateKnowledgeBase so that exactly the given
 * fields are searchable.
 *
 * The list replaces the current one, so it keeps every field that is
 * already declared: a field that is turned off stays in the list as
 * DISABLED instead of being removed. A field is added only when it becomes
 * searchable.
 *
 * @param current metadataConfigurations from GetKnowledgeBase.
 * @param searchable Names of the fields to make searchable.
 */
export function nextConfigurations(
	current: MetadataConfiguration[],
	searchable: string[],
): MetadataConfiguration[] {
	const unknown = searchable.filter((name) => !Object.hasOwn(FIELDS, name));
	if (unknown.length > 0) {
		throw new InvalidRequestError(
			`Not a field of the sample reports: ${unknown.join(", ")}`,
		);
	}
	const wanted = new Set(searchable);
	const next: MetadataConfiguration[] = current.map((item) => ({
		name: item.name,
		type: item.type,
		searchability: wanted.has(item.name ?? "") ? "ENABLED" : "DISABLED",
	}));
	const declared = new Set(current.map((item) => item.name));
	for (const name of Object.keys(FIELDS)) {
		if (wanted.has(name) && !declared.has(name)) {
			next.push({ name, type: FIELDS[name], searchability: "ENABLED" });
		}
	}
	return next;
}

/** Describe the six fields of the sample from the current configuration. */
export function fieldStates(current: MetadataConfiguration[]): FieldState[] {
	const enabled = new Set(
		current
			.filter((item) => item.searchability === "ENABLED")
			.map((item) => item.name),
	);
	return Object.entries(FIELDS).map(([name, type]) => ({
		name,
		type,
		searchable: enabled.has(name),
	}));
}

export interface BedrockKnowledgeBaseOptions {
	readonly agent: BedrockAgentClient;
	readonly runtime: BedrockAgentRuntimeClient;
	readonly knowledgeBaseId: string;
	readonly dataSourceId: string;
}

/** The knowledge base of the sample, through the AWS SDK. */
export class BedrockKnowledgeBase implements KnowledgeBaseService {
	private readonly options: BedrockKnowledgeBaseOptions;

	constructor(options: BedrockKnowledgeBaseOptions) {
		this.options = options;
	}

	async getState(): Promise<KnowledgeBaseSnapshot> {
		const { agent, knowledgeBaseId, dataSourceId } = this.options;
		const [{ knowledgeBase }, { ingestionJobSummaries }] = await Promise.all([
			agent.send(new GetKnowledgeBaseCommand({ knowledgeBaseId })),
			agent.send(
				new ListIngestionJobsCommand({
					knowledgeBaseId,
					dataSourceId,
					sortBy: { attribute: "STARTED_AT", order: "DESCENDING" },
					maxResults: 1,
				}),
			),
		]);
		const job = ingestionJobSummaries?.[0];
		const lastSync: SyncSummary | null = job
			? {
					status: job.status ?? "UNKNOWN",
					startedAt: job.startedAt?.toISOString() ?? null,
					updatedAt: job.updatedAt?.toISOString() ?? null,
					statistics: Object.fromEntries(
						Object.entries(job.statistics ?? {}).filter(
							(entry): entry is [string, number] =>
								typeof entry[1] === "number",
						),
					),
					// The summary has no failure reasons. A partial failure shows
					// in the statistics as numberOfDocumentsFailed.
					failureReasons: [],
				}
			: null;
		return {
			knowledgeBaseId,
			name: knowledgeBase?.name ?? "",
			status: knowledgeBase?.status ?? "UNKNOWN",
			failureReasons: knowledgeBase?.failureReasons ?? [],
			fields: fieldStates(knowledgeBase?.metadataConfigurations ?? []),
			lastSync,
		};
	}

	async setSearchableFields(names: string[]): Promise<KnowledgeBaseSnapshot> {
		const { agent, knowledgeBaseId } = this.options;
		// UpdateKnowledgeBase requires the name, the role, and the
		// configuration of the knowledge base, so read them first. The same
		// response holds the current fields, which the new list must keep.
		const { knowledgeBase } = await agent.send(
			new GetKnowledgeBaseCommand({ knowledgeBaseId }),
		);
		if (!knowledgeBase) {
			throw new Error("GetKnowledgeBase returned no knowledge base.");
		}
		await agent.send(
			new UpdateKnowledgeBaseCommand({
				knowledgeBaseId,
				name: knowledgeBase.name,
				description: knowledgeBase.description,
				roleArn: knowledgeBase.roleArn,
				knowledgeBaseConfiguration: knowledgeBase.knowledgeBaseConfiguration,
				metadataConfigurations: nextConfigurations(
					knowledgeBase.metadataConfigurations ?? [],
					names,
				),
			}),
		);
		return this.getState();
	}

	async search(
		query: string,
		filter?: MetadataFilter,
	): Promise<SearchResult[]> {
		const { runtime, knowledgeBaseId } = this.options;
		// The request is the same whether or not fields are searchable. The
		// setting is on the knowledge base.
		const { retrievalResults } = await runtime.send(
			new RetrieveCommand({
				knowledgeBaseId,
				retrievalQuery: { text: query },
				retrievalConfiguration: {
					managedSearchConfiguration: {
						numberOfResults: TOP,
						...(filter ? { filter } : {}),
					},
				},
			}),
		);
		return (retrievalResults ?? []).map((result, index) => {
			const metadata = result.metadata as Record<string, unknown> | undefined;
			const documentId = result.documentId ?? documentIdOf(metadata);
			return {
				rank: index + 1,
				reportId: reportId(documentId),
				documentId,
				score: result.score ?? null,
				text: result.content?.text ?? "",
				metadata: reportMetadata(metadata),
			};
		});
	}

	async ask(
		question: string,
		filter: MetadataFilter | undefined,
		signal: AbortSignal,
	): Promise<AsyncIterable<AgenticEvent>> {
		const { runtime, knowledgeBaseId } = this.options;
		const { stream } = await runtime.send(
			new AgenticRetrieveStreamCommand({
				messages: [{ role: "user", content: { text: question } }],
				retrievers: [
					{
						configuration: {
							knowledgeBase: {
								knowledgeBaseId,
								// Every search of the agent uses the filter.
								...(filter ? { retrievalOverrides: { filter } } : {}),
							},
						},
					},
				],
				// Managed models plan the searches, rerank the results, and
				// write the answer.
				agenticRetrieveConfiguration: {
					foundationModelType: "MANAGED",
					rerankingModelType: "MANAGED",
				},
			}),
			{ abortSignal: signal },
		);
		if (!stream) {
			throw new Error("AgenticRetrieveStream returned no stream.");
		}
		return stream;
	}
}
