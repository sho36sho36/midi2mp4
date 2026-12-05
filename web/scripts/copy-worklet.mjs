import { copyFile, mkdir } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const publicDirectory = resolve(projectRoot, "public");

await mkdir(publicDirectory, { recursive: true });
await copyFile(
  resolve(projectRoot, "node_modules/spessasynth_lib/dist/spessasynth_processor.min.js"),
  resolve(publicDirectory, "spessasynth_processor.min.js"),
);