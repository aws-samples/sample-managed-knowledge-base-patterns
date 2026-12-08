import type { MetadataConfiguration } from "@aws-sdk/client-bedrock-agent";
import { describe, expect, test } from "vitest";
import fixture from "../../tests/fixtures/scoring.json" with { type: "json" };
import { userFromClaims } from "./auth.ts";
import { filterFor } from "./filters.ts";
import {
	documentIdOf,
	FIELDS,
	fieldStates,
	InvalidRequestError,
	nextConfigurations,
	reportId,
	reportMetadata,
} from "./knowledge-base.ts";

const BLOG_FIELDS = ["author", "product_model", "projects", "status"];

describe("reportId", () => {
	// The same cases as tests/test_common.py, so both languages agree.
	test.each(fixture.reportIds)("$documentId is $reportId", (item) => {
		expect(reportId(item.documentId)).toBe(item.reportId);
	});
});

describe("nextConfigurations", () => {
	test("declares the fields of the blog post, each with its type", () => {
		expect(nextConfigurations([], BLOG_FIELDS)).toEqual([
			{ name: "author", type: "STRING", searchability: "ENABLED" },
			{ name: "product_model", type: "STRING", searchability: "ENABLED" },
			{ name: "projects", type: "STRING_LIST", searchability: "ENABLED" },
			{ name: "status", type: "STRING", searchability: "ENABLED" },
		]);
	});

	test("turns a declared field off instead of removing it", () => {
		const current = nextConfigurations([], BLOG_FIELDS);
		expect(nextConfigurations(current, ["author"])).toEqual([
			{ name: "author", type: "STRING", searchability: "ENABLED" },
			{ name: "product_model", type: "STRING", searchability: "DISABLED" },
			{ name: "projects", type: "STRING_LIST", searchability: "DISABLED" },
			{ name: "status", type: "STRING", searchability: "DISABLED" },
		]);
	});

	test("keeps a field that was declared outside the web app, with its type", () => {
		const current: MetadataConfiguration[] = [
			{ name: "region", type: "STRING_LIST", searchability: "ENABLED" },
		];
		expect(nextConfigurations(current, ["doc_id"])).toEqual([
			{ name: "region", type: "STRING_LIST", searchability: "DISABLED" },
			{ name: "doc_id", type: "STRING", searchability: "ENABLED" },
		]);
	});

	test("doesn't declare a field that stays off", () => {
		expect(nextConfigurations([], [])).toEqual([]);
	});

	test.each(["salary", "__proto__", "toString", ""])(
		"rejects %j, which isn't an attribute of the reports",
		(name) => {
			expect(() => nextConfigurations([], ["author", name])).toThrow(
				InvalidRequestError,
			);
		},
	);
});

describe("fieldStates", () => {
	test("lists the six attributes and marks the searchable ones", () => {
		const states = fieldStates([
			{ name: "author", type: "STRING", searchability: "ENABLED" },
			{ name: "status", type: "STRING", searchability: "DISABLED" },
		]);
		expect(states.map((state) => state.name)).toEqual(Object.keys(FIELDS));
		expect(states.filter((state) => state.searchable)).toEqual([
			{ name: "author", type: "STRING", searchable: true },
		]);
	});
});

describe("reportMetadata", () => {
	test("keeps the attributes of the sample and drops the rest", () => {
		expect(
			reportMetadata({
				author: "Mary Major",
				product_model: "XR-350",
				projects: ["Quartz", "Plant 2 expansion"],
				status: "draft",
				department: "Field Service",
				doc_id: "DOC-1002",
				_source_uri: "https://amzn-s3-demo-bucket.s3.amazonaws.com/reports/report-02.txt",
				_chunk_id: "abc",
			}),
		).toEqual({
			author: "Mary Major",
			product_model: "XR-350",
			projects: ["Quartz", "Plant 2 expansion"],
			status: "draft",
			department: "Field Service",
			doc_id: "DOC-1002",
		});
	});

	test("a single project that comes back as a string becomes a list", () => {
		expect(reportMetadata({ projects: "Osprey" }).projects).toEqual(["Osprey"]);
	});

	test("missing metadata gives no attributes", () => {
		expect(reportMetadata(undefined)).toEqual({});
	});
});

describe("documentIdOf", () => {
	test("prefers the S3 URI over the HTTPS URL", () => {
		expect(
			documentIdOf({
				_document_id: "s3://amzn-s3-demo-bucket/reports/report-02.txt",
				_source_uri: "https://amzn-s3-demo-bucket.s3.amazonaws.com/reports/report-02.txt",
			}),
		).toBe("s3://amzn-s3-demo-bucket/reports/report-02.txt");
	});

	test("is empty without metadata", () => {
		expect(documentIdOf(undefined)).toBe("");
	});
});

describe("userFromClaims", () => {
	test("reads the email, the admins group, and the department", () => {
		expect(
			userFromClaims({
				email: "quality@example.com",
				"cognito:groups": ["reviewers"],
				"custom:department": "Quality",
			}),
		).toEqual({
			email: "quality@example.com",
			isAdmin: false,
			department: "Quality",
		});
		expect(
			userFromClaims({ "cognito:groups": ["admins", "reviewers"] }),
		).toEqual({ email: null, isAdmin: true, department: null });
	});

	test.each([
		[{ "cognito:groups": "admins" }],
		[{ "cognito:groups": ["administrators"] }],
		[{ groups: ["admins"] }],
	])("%j isn't an administrator", (claims) => {
		expect(userFromClaims(claims).isAdmin).toBe(false);
	});

	test.each([[""], [5], [null], [["Quality"]]])(
		"a department of %j is no department",
		(department) => {
			expect(
				userFromClaims({ "custom:department": department }).department,
			).toBeNull();
		},
	);
});

describe("filterFor", () => {
	test("a user with a department searches only that department", () => {
		expect(
			filterFor({ email: null, isAdmin: false, department: "Quality" }),
		).toEqual({ equals: { key: "department", value: "Quality" } });
	});

	test("an administrator without a department has no filter", () => {
		expect(
			filterFor({ email: null, isAdmin: true, department: null }),
		).toBeUndefined();
	});
});
