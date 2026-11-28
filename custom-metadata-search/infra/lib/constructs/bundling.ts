import { execFileSync, spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import * as cdk from "aws-cdk-lib";

/**
 * Local files that must not end up in assets: caches and dotfiles that
 * test runs, linters, and editors create next to the sources.
 */
export const LOCAL_ARTIFACTS = [".*", "__pycache__"];

const NODE_IMAGE = "public.ecr.aws/docker/library/node:24-bookworm-slim";

/** Return true when an executable is available on PATH. */
function hasCommand(command: string): boolean {
	return spawnSync(command, ["--version"], { stdio: "ignore" }).status === 0;
}

/** Run `npm ci` and `npm run build` in a package of the sample. */
function npmBuild(packagePath: string): void {
	execFileSync("npm", ["ci"], { cwd: packagePath, stdio: "inherit" });
	execFileSync("npm", ["run", "build"], { cwd: packagePath, stdio: "inherit" });
}

/**
 * Bundling for the Vite single-page app. Runs `npm ci` and `npm run build`
 * locally when npm is installed and falls back to the Node.js image.
 */
export function viteAppBundling(appPath: string): cdk.BundlingOptions {
	return {
		image: cdk.DockerImage.fromRegistry(NODE_IMAGE),
		command: [
			"bash",
			"-c",
			"npm ci --cache /tmp/npm-cache && npm run build && cp -R dist/. /asset-output/",
		],
		local: {
			tryBundle(outputDir: string): boolean {
				if (!hasCommand("npm")) {
					return false;
				}
				npmBuild(appPath);
				fs.cpSync(path.join(appPath, "dist"), outputDir, { recursive: true });
				return true;
			},
		},
	};
}

/** Folder of the backend, relative to the root of the sample. */
export const BACKEND_DIR = "backend";

/** The bundle that `npm run build` writes, relative to the backend folder. */
const BUNDLE = "dist/index.cjs";

/**
 * The files of the sample that the backend bundle is built from, as
 * .gitignore patterns relative to the root of the sample: the backend
 * sources and the question set that the server returns. The asset is the
 * root of the sample, because the server imports data/questions.json.
 */
export const BACKEND_SOURCES = [
	"/*",
	`!/${BACKEND_DIR}`,
	`/${BACKEND_DIR}/node_modules`,
	`/${BACKEND_DIR}/dist`,
	`/${BACKEND_DIR}/coverage`,
	"!/data",
	"/data/*",
	"!/data/questions.json",
	".*",
];

/**
 * Bundling for the Lambda Web Function. esbuild writes the HTTP server and
 * its dependencies, including the AWS SDK, to one CommonJS file, which is
 * deployed as index.js, the file the Node.js runtime of Web Functions
 * starts. The runtime doesn't include the AWS SDK. Bundles locally when npm
 * is installed and falls back to the Node.js image.
 *
 * @param samplePath Root of the sample, which is the asset path.
 */
export function webFunctionBundling(samplePath: string): cdk.BundlingOptions {
	const backendPath = path.join(samplePath, BACKEND_DIR);
	return {
		image: cdk.DockerImage.fromRegistry(NODE_IMAGE),
		command: [
			"bash",
			"-c",
			`cd ${BACKEND_DIR} && npm ci --cache /tmp/npm-cache && npm run build && cp ${BUNDLE} /asset-output/index.js`,
		],
		local: {
			tryBundle(outputDir: string): boolean {
				if (!hasCommand("npm")) {
					return false;
				}
				npmBuild(backendPath);
				fs.copyFileSync(
					path.join(backendPath, BUNDLE),
					path.join(outputDir, "index.js"),
				);
				return true;
			},
		},
	};
}
