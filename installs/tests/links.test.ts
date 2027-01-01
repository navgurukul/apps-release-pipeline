// node --test installs/tests/links.test.ts   (Node 24, no packages needed)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { read } from "../function/handler.ts";

const html = readFileSync(new URL("../links.html", import.meta.url), "utf8");
const part = (id: string) => html.match(new RegExp(`<script[^>]* id="${id}">([\\s\\S]*?)</script>`))![1];
const APPS = JSON.parse(part("apps"));
const ccc = APPS.find((a: { tag: string }) => a.tag === "ccc");
const tidbit = APPS.find((a: { tag: string }) => a.tag === "tidbit");

type Made = { link?: string; who?: string; campaign?: string; problem?: string };
const make: (app: unknown, who: string, purpose: string) => Made = vm.runInNewContext(`${part("maker")}; make`, { encodeURIComponent });

test("writes the link in the README's format", () => {
  const readme = readFileSync(new URL("../README.md", import.meta.url), "utf8");
  const { link } = make(ccc, "Kiran", "growth");
  assert.equal(link, "https://play.google.com/store/apps/details?id=org.navgurukul.ccc&referrer=utm_source%3Dkiran%26utm_medium%3Dreferral%26utm_campaign%3Dccc_growth");
  assert.ok(readme.includes(link!), "the README's example is another link");
});

test("the counter keeps exactly what the link says", () => {
  const { link } = make(tidbit, " Open Links Foundation ", "NGO pilot");
  // What Play hands the app: the referrer, decoded once.
  const tags = new URLSearchParams(new URL(link!).searchParams.get("referrer")!);
  const kept = read(JSON.stringify({
    id: "0b9e2c1e-6a57-4f0e-9c39-5b1f6f1f2a10", app: "org.navgurukul.ccc", installed_on: "2026-12-29",
    source: tags.get("utm_source"), medium: tags.get("utm_medium"), campaign: tags.get("utm_campaign"),
  }), Date.parse("2026-12-29T06:30:00Z"))!;
  assert.deepEqual([kept.source, kept.medium, kept.campaign], ["open_links_foundation", "referral", "tidbit_ngo_pilot"]);
});

test("one person has one name, however it is typed", () => {
  for (const typed of ["Asha K.", "asha-k", " ASHA  K ", "Ásha K"]) assert.equal(make(ccc, typed, "growth").who, "asha_k");
});

test("doesn't say the app twice", () => {
  assert.equal(make(ccc, "kiran", "ccc growth").campaign, "ccc_growth");
  assert.equal(make(ccc, "kiran", "CCC_growth").campaign, "ccc_growth");
});

test("gives no link for what it can't use", () => {
  const refused: [string, string][] = [
    ["", "growth"], ["kiran", " "], ["kiran@example.org", "growth"], ["98765 43210", "growth"], ["kiran", "+91 98765-43210"],
    ["किरण", "growth"], ["kiran", "!!"], ["k".repeat(81), "growth"], ["kiran", "g".repeat(80)],
  ];
  for (const [who, purpose] of refused) {
    const made = make(ccc, who, purpose);
    assert.equal(made.link, undefined, `${who} / ${purpose}`);
    assert.equal(typeof made.problem, "string");
  }
  assert.ok(make(ccc, "batch 2027", "pilot 2026-12-29").link);
});

/** The page with just enough of a browser under it to fill in the boxes and press the button. */
function open(clipboard: (text: string) => Promise<void>, apps = APPS) {
  const elements: Record<string, any> = {};
  for (const [, id] of html.matchAll(/ id="(\w+)"/g)) {
    elements[id] = {
      value: "", textContent: "", className: "", hidden: false, disabled: false, on: {} as Record<string, () => unknown>,
      addEventListener(name: string, run: () => unknown) { this.on[name] = run; },
      add(option: { value: string }) { this.value ||= option.value; },
    };
  }
  elements.apps.textContent = JSON.stringify(apps);
  let marked: unknown;
  vm.runInNewContext(`${part("maker")};${part("page")}`, {
    document: { getElementById: (id: string) => elements[id] ?? assert.fail(`no ${id} on the page`) },
    navigator: { clipboard: { writeText: clipboard } },
    getSelection: () => ({ selectAllChildren: (e: unknown) => { marked = e; } }),
    Option: class { text: string; value: string; constructor(text: string, value: string) { this.text = text; this.value = value; } },
  });
  const type = (id: string, value: string) => { elements[id].value = value; elements[id].on.input(); };
  return { ...elements, type, marked: () => marked } as any;
}

test("the page shows the link, says how it is counted, and copies it", async () => {
  const copied: string[] = [];
  const page = open(async (text) => void copied.push(text), [...APPS, { tag: "new_app", name: "New App", package: "org.navgurukul.new", counts: false }]);
  assert.ok(page.copy.disabled && page.link.hidden);
  page.type("who", "Kiran");
  assert.ok(page.copy.disabled);
  page.type("purpose", "growth");
  assert.equal(page.link.hidden, false);
  assert.equal(page.says.textContent, "Counted as kiran, for ccc_growth.");
  await page.copy.on.click();
  assert.deepEqual(copied, [make(ccc, "Kiran", "growth").link]);
  assert.equal(page.copy.textContent, "Copied");
  page.type("app", "new_app");
  assert.match(page.says.textContent, /New App doesn't count installs yet/);
  assert.equal(page.copy.textContent, "Copy link");
  page.type("who", "kiran@example.org");
  assert.ok(page.copy.disabled && page.link.hidden && page.says.className === "bad");
});

test("marks the link when the browser won't copy", async () => {
  const page = open(async () => { throw new Error("not allowed"); });
  page.type("who", "kiran");
  page.type("purpose", "growth");
  await page.copy.on.click();
  assert.equal(page.marked(), page.link);
});
