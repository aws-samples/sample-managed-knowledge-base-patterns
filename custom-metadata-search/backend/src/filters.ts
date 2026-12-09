import type { UserInfo } from "./types.ts";

/** A metadata filter of Retrieve and AgenticRetrieveStream. */
export type MetadataFilter = {
	equals: { key: string; value: string };
};

/** The metadata attribute that holds the department of a report. */
export const DEPARTMENT_KEY = "department";

export class DepartmentRequiredError extends Error {}

/**
 * Return the metadata filter for the searches of a user, or undefined when
 * the user is an administrator. A non-admin must have a department.
 *
 * The filter comes only from the verified claims of the user. Nothing in
 * the request body or in the question can add, change, or remove it, so a
 * user can't widen their own access by asking differently. The search and
 * the ask routes both call this function.
 */
export function filterFor(user: UserInfo): MetadataFilter | undefined {
	if (user.isAdmin) {
		return undefined;
	}
	if (!user.department) {
		throw new DepartmentRequiredError();
	}
	return { equals: { key: DEPARTMENT_KEY, value: user.department } };
}
