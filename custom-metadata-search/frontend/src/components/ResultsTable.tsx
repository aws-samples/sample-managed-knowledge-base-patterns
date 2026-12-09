import Box from "@cloudscape-design/components/box";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import type { ReportMetadata, SearchResult } from "../api/types";

interface ResultsTableProps {
	results: SearchResult[];
	/** The relevant reports, when the query is a question of the question set. */
	expected?: string[];
	/** Use dense rows, for two tables on one screen. */
	compact?: boolean;
}

type Column = TableProps.ColumnDefinition<SearchResult>;

const NO_WRAP = { whiteSpace: "nowrap" } as const;

function metadataColumn(id: keyof ReportMetadata, header: string): Column {
	return {
		id,
		header,
		cell: (item) => {
			const value = item.metadata[id];
			return (Array.isArray(value) ? value.join(", ") : value) ?? "-";
		},
	};
}

/** The ranked results of one search, with the metadata of each report. */
export function ResultsTable({
	results,
	expected,
	compact,
}: ResultsTableProps) {
	const relevant = expected ? new Set(expected) : null;
	const columns: Column[] = [
		{ id: "rank", header: "Rank", cell: (item) => item.rank, width: 70 },
		{
			id: "report",
			header: "Report",
			cell: (item) => <span style={NO_WRAP}>{item.reportId}</span>,
			isRowHeader: true,
			minWidth: 110,
		},
		...(relevant
			? [
					{
						id: "relevant",
						header: "Relevant",
						cell: (item: SearchResult) =>
							relevant.has(item.reportId) ? (
								<StatusIndicator type="success">Yes</StatusIndicator>
							) : (
								<Box color="text-status-inactive">No</Box>
							),
					},
				]
			: []),
		{
			id: "score",
			header: "Score",
			cell: (item) => (item.score === null ? "-" : item.score.toFixed(2)),
		},
		metadataColumn("author", "Author"),
		metadataColumn("product_model", "Product model"),
		metadataColumn("projects", "Projects"),
		metadataColumn("status", "Status"),
		metadataColumn("department", "Department"),
		{
			id: "text",
			header: "Text",
			cell: (item) => item.text,
			minWidth: 320,
		},
	];

	return (
		<Table
			variant="embedded"
			wrapLines
			contentDensity={compact ? "compact" : "comfortable"}
			trackBy="rank"
			items={results}
			columnDefinitions={columns}
			empty={<Box textAlign="center">No results</Box>}
		/>
	);
}
