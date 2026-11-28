// The JSON shapes of the API. A copy of backend/src/types.ts: keep the two files identical below this line.

export type FieldType = "STRING" | "STRING_LIST";

/** One metadata attribute of the sample reports and whether it's searchable. */
export interface FieldState {
	name: string;
	type: FieldType;
	searchable: boolean;
}

/** The latest sync (ingestion job) of the data source. */
export interface SyncSummary {
	status: string;
	startedAt: string | null;
	updatedAt: string | null;
	statistics: Record<string, number>;
	failureReasons: string[];
}

/** The signed-in user, from the claims of the verified ID token. */
export interface UserInfo {
	email: string | null;
	/** Member of the admins group, who can change the searchable fields. */
	isAdmin: boolean;
	/** When set, every search of this user is filtered to this department. */
	department: string | null;
}

/** Response of GET /api/knowledge-base and PUT /api/searchable-fields. */
export interface KnowledgeBaseState {
	knowledgeBaseId: string;
	name: string;
	/** ACTIVE, UPDATING, UPDATE_UNSUCCESSFUL, and so on. */
	status: string;
	failureReasons: string[];
	/** The six attributes of the sample reports, in a fixed order. */
	fields: FieldState[];
	lastSync: SyncSummary | null;
	user: UserInfo;
}

/** Body of PUT /api/searchable-fields: the names of the fields to make searchable. */
export interface SearchableFieldsRequest {
	searchable: string[];
}

/** The metadata attributes of a report, as returned with each result. */
export interface ReportMetadata {
	author?: string;
	product_model?: string;
	projects?: string[];
	status?: string;
	department?: string;
	doc_id?: string;
}

export interface SearchResult {
	/** Position in the results, starting at 1. */
	rank: number;
	/** The report, such as report-02, taken from the document ID. */
	reportId: string;
	/** The document ID that Retrieve returns, such as s3://bucket/reports/report-02.txt. */
	documentId: string;
	score: number | null;
	text: string;
	metadata: ReportMetadata;
}

/** Body of POST /api/search. */
export interface SearchRequest {
	query: string;
}

/** Response of POST /api/search: the top five results. */
export interface SearchResponse {
	query: string;
	/** The department filter that the server added for this user, if any. */
	departmentFilter: string | null;
	results: SearchResult[];
}

export type QuestionGroup =
	| "author"
	| "model"
	| "project"
	| "status"
	| "combined"
	| "control"
	| "variant";

/** A labeled question of data/questions.json. */
export interface Question {
	id: string;
	group: QuestionGroup;
	text: string;
	/** For the variant group: what the question changes. */
	note?: string;
	/** The reports that are relevant to the question. */
	expected: string[];
}

/** Response of GET /api/questions. */
export interface QuestionsResponse {
	questions: Question[];
}

/** Body of POST /api/ask. The response is a stream of server-sent events. */
export interface AskRequest {
	question: string;
}

// Server-sent events of POST /api/ask. Each event has a name (the `event` field) and JSON
// data. Lines that start with a colon are heartbeats and carry no data.

/** `trace`: one step of the agent, such as a search that started or finished. */
export interface AskTraceEvent {
	/** Planning, Retrieval, and so on. */
	step: string;
	/** IN_PROGRESS, SUCCEEDED, or FAILED. */
	status: string;
	message: string;
	/** The queries of the searches that a Planning step decided to run. */
	queries: string[];
	/** The reports that a Retrieval step returned. */
	reportIds: string[];
}

/** `text`: the next piece of the answer. */
export interface AskTextEvent {
	text: string;
}

/** A report that the answer cites. */
export interface AskCitation {
	reportId: string;
	metadata: ReportMetadata;
}

/** `result`: the final answer and the reports it cites. Sent once. */
export interface AskResultEvent {
	answer: string;
	citations: AskCitation[];
	/** The department filter that the server added for this user, if any. */
	departmentFilter: string | null;
}

/** `error`: the stream failed. Sent at most once, and nothing follows it. */
export interface AskErrorEvent {
	message: string;
}

/** Body of every error response of the JSON routes. */
export interface ErrorResponse {
	message: string;
}
