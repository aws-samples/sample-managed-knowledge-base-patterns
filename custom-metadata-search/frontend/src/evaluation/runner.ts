export interface RunOptions {
	/** Stop starting new items when this signal is aborted. */
	signal?: AbortSignal;
	/** Called after each item finishes, with the number of finished items. */
	onProgress?: (done: number, total: number) => void;
}

/**
 * Run a worker over every item, with at most `limit` running at a time, and
 * return the results in the order of the items.
 *
 * When a worker fails or the signal is aborted, no further item starts and
 * the returned promise rejects with that error. Items that are already
 * running finish, but their results are dropped.
 */
export async function mapWithConcurrency<T, R>(
	items: readonly T[],
	limit: number,
	worker: (item: T, index: number) => Promise<R>,
	options: RunOptions = {},
): Promise<R[]> {
	if (!Number.isInteger(limit) || limit < 1) {
		throw new RangeError(`limit must be a positive whole number, not ${limit}`);
	}
	const results = new Array<R>(items.length);
	let next = 0;
	let done = 0;
	let stopped = false;

	// Each lane takes the next item until none is left or another lane failed.
	async function lane(): Promise<void> {
		try {
			while (!stopped && next < items.length) {
				options.signal?.throwIfAborted();
				const index = next++;
				results[index] = await worker(items[index] as T, index);
				done++;
				if (!stopped) {
					options.onProgress?.(done, items.length);
				}
			}
		} catch (error) {
			stopped = true;
			throw error;
		}
	}

	await Promise.all(
		Array.from({ length: Math.min(limit, items.length) }, () => lane()),
	);
	return results;
}
