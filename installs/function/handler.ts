// What the install counter does with a request, apart from Deno and the database, so that plain Node can test it.

export type Count = {
  id: string;
  app: string;
  version: number;
  installed_on: string;
  source: string;
  medium: string;
  campaign: string;
  content: string;
};

/** The apps that count their installs. Anything else is refused. */
export const APPS = [
  "org.navgurukul.ccc", // CCC Practice
  "org.navgurukul.ellatutor", // Ella
  "org.navgurukul.crumbs", // Crumbs
  "com.navgurukul.tidbit", // Tidbit
  "org.navgurukul.grammarpower", // Grammar Power
  "org.navgurukul.wordpower", // Word Power
  "org.navgurukul.kagaz", // Kagaz
  "org.navgurukul.noodle", // Noodle: only installs from a shared link, and no version (it is for children)
];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const LONGEST_BODY = 4000;
const LONGEST_TAG = 80;

/** The count in a request's body, or null if it isn't one. `now` is in milliseconds. */
export function read(body: string, now: number): Count | null {
  let said: Record<string, unknown>;
  try {
    said = JSON.parse(body);
  } catch {
    return null;
  }
  if (said === null || typeof said !== "object") return null;
  const { id, app, installed_on: day, version } = said;
  if (typeof id !== "string" || !UUID.test(id)) return null;
  if (typeof app !== "string" || !APPS.includes(app)) return null;
  if (typeof day !== "string" || !DAY.test(day)) return null;
  const at = Date.parse(`${day}T00:00:00Z`);
  if (Number.isNaN(at) || new Date(at).toISOString().slice(0, 10) !== day) return null;
  // A phone whose clock is wrong is still an install: it is counted under today.
  const right = at >= Date.UTC(2025, 0, 1) && at < now + 2 * 86_400_000;
  const tag = (name: string) => {
    const value = said[name];
    // deno-lint-ignore no-control-regex
    return typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, LONGEST_TAG) : "";
  };
  return {
    id,
    app,
    version: Number.isSafeInteger(version) && (version as number) >= 0 ? (version as number) : 0,
    installed_on: right ? day : new Date(now + 5.5 * 3_600_000).toISOString().slice(0, 10),
    source: tag("source"),
    medium: tag("medium"),
    campaign: tag("campaign"),
    content: tag("content"),
  };
}

export type Table = {
  /** Keeps a count unless one with its id is already there. */
  save: (count: Count) => Promise<void>;
  /** Whether counts could be kept now. */
  ready: () => Promise<boolean>;
};

/** Answers a request: an app's POST with its count, or a GET that asks whether the counter works and which apps it takes. */
export async function handle(request: Request, { save, ready }: Table, now = Date.now()): Promise<Response> {
  if (request.method === "GET") {
    const ok = await ready().catch(() => false);
    return new Response(ok ? ["ok", ...APPS].join("\n") : "no table", { status: ok ? 200 : 503 });
  }
  if (request.method !== "POST") return new Response(null, { status: 405, headers: { allow: "GET, POST" } });
  if (Number(request.headers.get("content-length") ?? 0) > LONGEST_BODY) return new Response(null, { status: 413 });
  const body = await request.text();
  if (body.length > LONGEST_BODY) return new Response(null, { status: 413 });
  const count = read(body, now);
  if (!count) return new Response(null, { status: 400 });
  try {
    await save(count);
  } catch (e) {
    // The app tries again later, with the same id.
    console.error("not saved:", e instanceof Error ? e.message : e);
    return new Response(null, { status: 503 });
  }
  return new Response(null, { status: 204 });
}
