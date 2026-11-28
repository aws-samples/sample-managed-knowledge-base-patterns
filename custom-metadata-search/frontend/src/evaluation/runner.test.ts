import { describe, expect, it } from "vitest";
import { mapWithConcurrency } from "./runner";

/** A promise that the test settles by hand. */
function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (error: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

/** Let the pending promise callbacks run. */
async function settle(): Promise<void> {
	for (let turn = 0; turn < 10; turn++) {
		await Promise.resolve();
	}
}

describe("mapWithConcurrency", () => {
	it("returns the results in the order of the items, whatever finishes first", async () => {
		const gates = [deferred<string>(), deferred<string>(), deferred<string>()];
		const run = mapWithConcurrency([0, 1, 2], 3, (item) => gates[item].promise);

		gates[2].resolve("c");
		gates[0].resolve("a");
		gates[1].resolve("b");

		await expect(run).resolves.toEqual(["a", "b", "c"]);
	});

	it("never runs more than the limit at a time", async () => {
		const gates = Array.from({ length: 7 }, () => deferred<number>());
		const started: number[] = [];
		let running = 0;
		let most = 0;
		const run = mapWithConcurrency(
			gates.map((_, index) => index),
			3,
			async (item) => {
				started.push(item);
				running++;
				most = Math.max(most, running);
				const value = await gates[item].promise;
				running--;
				return value;
			},
		);

		await settle();
		expect(started).toEqual([0, 1, 2]);

		gates[1].resolve(10);
		await settle();
		expect(started).toEqual([0, 1, 2, 3]);

		gates.forEach((gate, index) => gate.resolve(index * 10));
		await expect(run).resolves.toEqual([0, 10, 20, 30, 40, 50, 60]);
		expect(most).toBe(3);
	});

	it("passes the index and reports progress after each item", async () => {
		const progress: string[] = [];
		const result = await mapWithConcurrency(
			["a", "b", "c", "d"],
			2,
			async (item, index) => `${index}:${item}`,
			{ onProgress: (done, total) => progress.push(`${done}/${total}`) },
		);

		expect(result).toEqual(["0:a", "1:b", "2:c", "3:d"]);
		expect(progress).toEqual(["1/4", "2/4", "3/4", "4/4"]);
	});

	it("handles an empty list and a limit larger than the list", async () => {
		await expect(mapWithConcurrency([], 3, async () => 1)).resolves.toEqual([]);
		await expect(
			mapWithConcurrency([1, 2], 10, async (item) => item * 2),
		).resolves.toEqual([2, 4]);
	});

	it("starts no further item after a worker fails, and rejects with its error", async () => {
		const gates = Array.from({ length: 5 }, () => deferred<number>());
		const started: number[] = [];
		const run = mapWithConcurrency(
			gates.map((_, index) => index),
			2,
			(item) => {
				started.push(item);
				return gates[item].promise;
			},
		);
		const outcome = run.then(
			() => "resolved",
			(error: unknown) => error,
		);

		await settle();
		gates[0].reject(new Error("throttled"));
		await settle();
		gates[1].resolve(1);

		const error = await outcome;
		expect(error).toBeInstanceOf(Error);
		expect((error as Error).message).toBe("throttled");
		expect(started).toEqual([0, 1]);
	});

	it("starts no further item after the signal is aborted", async () => {
		const controller = new AbortController();
		const started: number[] = [];
		const run = mapWithConcurrency(
			[0, 1, 2, 3],
			1,
			async (item) => {
				started.push(item);
				if (item === 1) {
					controller.abort();
				}
				return item;
			},
			{ signal: controller.signal },
		);

		await expect(run).rejects.toMatchObject({ name: "AbortError" });
		expect(started).toEqual([0, 1]);
	});

	it.each([0, -1, 1.5, Number.NaN])("rejects the limit %p", async (limit) => {
		await expect(
			mapWithConcurrency([1], limit, async (item) => item),
		).rejects.toBeInstanceOf(RangeError);
	});
});
