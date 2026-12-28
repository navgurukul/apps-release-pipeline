// The install counter, as a Supabase Edge Function named "installs". Apps send one count for each install to it; see
// ../README.md. Deployed without Supabase's own token check, because a phone that has just installed an app has no token.
import postgres from "npm:postgres@3.4.5";
import { handle } from "./handler.ts";
import { INSERT, values } from "./insert.ts";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, { max: 1, prepare: false, idle_timeout: 20, connect_timeout: 10 });

Deno.serve((request) => handle(request, async (count) => { await sql.unsafe(INSERT, values(count)); }));
