import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { dispatchCollection, isSlot } from "./src/index.js";

const config = readFileSync(new URL("./wrangler.jsonc", import.meta.url), "utf8");
const [minute, hours] = config.match(/"crons": \["(\S+) (\S+) \* \* \*"\]/).slice(1);

for (const [season, day] of [["EST", "2026-12-23"], ["EDT", "2026-07-15"]]) {
  test(`the cron hits each slot once a day in ${season}`, () => {
    const hits = hours.split(",").filter((hour) =>
      isSlot(Date.parse(`${day}T${hour.padStart(2, "0")}:${minute.padStart(2, "0")}:00Z`)));
    assert.equal(hits.length, 4);
  });
}

test("dispatch requests one full Instagram collection on main", async () => {
  const calls = [];
  await dispatchCollection("test-token", async (...call) => (calls.push(call), { ok: true }));
  assert.equal(calls.length, 1);
  assert.match(calls[0][0], /collect-instagram\.yml\/dispatches$/);
  assert.deepEqual(JSON.parse(calls[0][1].body), { ref: "main", inputs: { full_collect: "true" } });
});

test("a rejected or unconfigured dispatch fails the scheduled event", async () => {
  await assert.rejects(dispatchCollection("test-token", async () => ({ ok: false, status: 401 })), /401/);
  await assert.rejects(dispatchCollection(undefined), /not configured/);
});
