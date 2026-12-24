import { createReadStream, readFileSync } from "node:fs";
import path from "node:path";
import { readResults } from "../../src/lib/constituency/contract";

const data = path.resolve(import.meta.dir, "../../public/data");
export const csvPath = path.join(data, "constituency/results.csv");
export const meta = JSON.parse(readFileSync(path.join(data, "constituency/results.meta.json"), "utf8"));
export const geojson = JSON.parse(readFileSync(path.join(data, "geo/westminster_2024_buc.geo.json"), "utf8"));
export const results = await readResults(meta, geojson, createReadStream(csvPath, "utf8"));
// The same release with every other outcome left out.
export const losingOnly = await readResults(meta, geojson,
  readFileSync(csvPath, "utf8").split(/(?<=\n)/).filter((line, i) => !i || line.includes(",share_losing,")));
export const first = results.byReform.get(meta.scenarios[0].reform);
