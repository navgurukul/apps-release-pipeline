// node --test installs/tests/handler.test.ts   (Node 24, no packages needed)
import assert from "node:assert/strict";
import { test } from "node:test";
import { APPS, type Count, handle, read } from "../function/handler.ts";

const NOW = Date.parse("2026-12-28T06:30:00Z");
const good = {
  id: "0b9e2c1e-6a57-4f0e-9c39-5b1f6f1f2a10", app: "org.navgurukul.ccc", installed_on: "2026-12-27",
  source: "kiran", medium: "referral", campaign: "ccc_growth", content: "", version: 7,
};
const post = (body: unknown) => new Request("https://example.org", { method: "POST", body: typeof body === "string" ? body : JSON.stringify(body) });

const ready = async () => true;

test("keeps what the app sends", async () => {
  const kept: Count[] = [];
  const answer = await handle(post(good), { save: async (c) => void kept.push(c), ready }, NOW);
  assert.equal(answer.status, 204);
  assert.deepEqual(kept, [good]);
});

test("refuses what isn't a count from one of our apps", async () => {
  const bad = [
    "", "null", "[]", "{", { ...good, id: "1" }, { ...good, app: "com.example" }, { ...good, installed_on: "2026-02-31" },
    { ...good, installed_on: undefined }, { ...good, id: { a: 1 } },
  ];
  for (const body of bad) {
    const answer = await handle(post(body), { save: () => assert.fail("saved it"), ready }, NOW);
    assert.equal(answer.status, 400, JSON.stringify(body));
  }
  assert.equal((await handle(post("x".repeat(5000)), { save: () => assert.fail(), ready }, NOW)).status, 413);
  assert.equal((await handle(new Request("https://example.org", { method: "PUT" }), { save: () => assert.fail(), ready }, NOW)).status, 405);
});

test("says try again when the database is away", async () => {
  const quiet = console.error;
  console.error = () => {};
  const answer = await handle(post(good), { save: async () => { throw new Error("no connection"); }, ready }, NOW);
  console.error = quiet;
  assert.equal(answer.status, 503);
});

test("says whether it works", async () => {
  const ask = async (ready: () => Promise<boolean>) => (await handle(new Request("https://example.org"), { save: () => assert.fail(), ready }, NOW)).status;
  assert.equal(await ask(ready), 200);
  assert.equal(await ask(async () => false), 503);
  assert.equal(await ask(async () => { throw new Error("no connection"); }), 503);
  // The daily check (tools/registry.py counter) reads which apps the running function takes.
  const answer = await handle(new Request("https://example.org"), { save: () => assert.fail(), ready }, NOW);
  assert.deepEqual((await answer.text()).split("\n"), ["ok", ...APPS]);
});

test("counts a phone whose clock is wrong under today, in India", () => {
  assert.equal(read(JSON.stringify({ ...good, installed_on: "1970-01-01" }), NOW)?.installed_on, "2026-12-28");
  assert.equal(read(JSON.stringify({ ...good, installed_on: "2031-01-01" }), Date.parse("2026-12-28T20:00:00Z"))?.installed_on, "2026-12-29");
});

test("counts a copy from before the app could count under the day it was installed", () => {
  const old = { ...good, app: "org.navgurukul.ellatutor", installed_on: "2026-10-05" };
  assert.equal(read(JSON.stringify(old), NOW)?.installed_on, "2026-10-05");
});

test("trims tags and drops everything it doesn't know", () => {
  const kept = read(JSON.stringify({ ...good, source: "  a\u0000b" + "c".repeat(200), medium: 5, email: "x@example.org" }), NOW)!;
  assert.equal(kept.source.length, 80);
  assert.ok(kept.source.startsWith("ab"));
  assert.equal(kept.medium, "");
  assert.ok(!("email" in kept));
});

test("keeps a count that says less, as Noodle's does", () => {
  const { version: _version, content: _content, ...less } = { ...good, app: "org.navgurukul.noodle", campaign: "noodle_growth" };
  assert.deepEqual(read(JSON.stringify(less), NOW), { ...less, version: 0, content: "" });
});
