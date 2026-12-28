// The install counter, as a Supabase Edge Function named "installs". Apps send one count for each install to it; see
// ../README.md. Deployed without Supabase's own token check, because a phone that has just installed an app has no token.
import postgres from "npm:postgres@3.4.5";
import { type Count, handle } from "./handler.ts";
import { INSERT, READY, values } from "./insert.ts";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, { max: 1, prepare: false, idle_timeout: 20, connect_timeout: 10 });

const table = {
  save: async (count: Count) => { await sql.unsafe(INSERT, values(count)); },
  ready: async () => (await sql.unsafe(READY))[0].ready === true,
};

Deno.serve((request) => handle(request, table));
