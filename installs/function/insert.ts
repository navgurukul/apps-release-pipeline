import type { Count } from "./handler.ts";

/** Keeps a count. One sent twice, because the first answer got lost on the way, is kept once. */
export const INSERT = `insert into installs.counted (id, app, version, installed_on, source, medium, campaign, content)
values ($1, $2, $3, $4, $5, $6, $7, $8) on conflict (id) do nothing`;

/** Whether this function may add a count: false or an error means that the table isn't there. */
export const READY = "select has_table_privilege('installs.counted', 'insert') as ready";

export const values = (c: Count) => [c.id, c.app, c.version, c.installed_on, c.source, c.medium, c.campaign, c.content];
