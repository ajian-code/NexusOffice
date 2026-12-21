import assert from "node:assert/strict";
import test from "node:test";
import { runOperations } from "../static/document-browser/operations.js";

const files = ["one", "two", "three"].map((id) => ({ id, name: `${id}.pptx` }));
test("independent mutations report success, refusal and editing skip; retry only failures", async () => {
  const calls = [], progress = [];
  const api = async (path) => {
    calls.push(path);
    if (path.endsWith("two")) throw Object.assign(Error("editing"), { code: "FILE_IN_USE" });
    if (path.endsWith("three")) throw Object.assign(Error("denied"), { code: "FILE_NOT_FOUND" });
  };
  const result = await runOperations(api, "trash", files, (done) => progress.push(done));
  assert.deepEqual(result.succeeded, [files[0]]);
  assert.equal(result.skipped[0].file.id, "two");
  assert.equal(result.failed[0].file.id, "three");
  assert.deepEqual(progress, [1, 2, 3]);
  const retry = [...result.failed, ...result.skipped].map(({ file }) => file);
  calls.length = 0;
  await runOperations(api, "trash", retry);
  assert.deepEqual(calls, ["/files/three", "/files/two"]);
});

for (const kind of ["trash", "restore"]) test(`${kind}: lost response is reconciled without a second mutation`, async () => {
  const calls = [];
  const result = await runOperations(async (path, options) => {
    calls.push([path, options?.method]);
    if (options) throw Object.assign(Error("offline"), { code: "NETWORK_ERROR" });
    return { deletedAt: kind === "trash" ? 100 : null };
  }, kind, [files[0]]);
  assert.equal(result.succeeded.length, 1);
  assert.equal(calls.filter(([, method]) => method).length, 1);
  assert.equal(calls[1][0], "/files/one?includeDeleted=true");
});

test("a failed verification or 404 never becomes a false success", async () => {
  const result = await runOperations(async (_, options) => {
    throw Object.assign(Error("missing"), { code: options ? "NETWORK_ERROR" : "FILE_NOT_FOUND" });
  }, "trash", [files[0]]);
  assert.equal(result.succeeded.length, 0);
  assert.match(result.failed[0].message, /结果未确认/);
});
