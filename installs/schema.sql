-- The install counter: one row for each install of one of NavGurukul's apps, and a view with a line for each link.
-- It lives in a schema of its own in the Supabase project "Ella Mobile". Nothing here touches Ella's tables, and
-- nobody can reach it through Supabase's API: only the function installs/function and the team's own queries can.

create schema if not exists installs;
revoke all on schema installs from public;

create table if not exists installs.counted (
  id uuid primary key, -- random, made by the app for this one count: a repeat has the same one
  app text not null check (length(app) <= 100),
  version bigint not null default 0,
  installed_on date not null, -- by Google Play, on the phone's calendar; before the count came in if the phone was offline
  source text not null default '' check (length(source) <= 80), -- who handed the link out: "kiran"
  medium text not null default '' check (length(medium) <= 80),
  campaign text not null default '' check (length(campaign) <= 80), -- what for: "ccc_growth"
  content text not null default '' check (length(content) <= 80),
  counted_at timestamptz not null default now()
);
create index if not exists counted_by_link on installs.counted (app, lower(source), lower(campaign));
alter table installs.counted enable row level security; -- and no policies, so no API role can read or write it

-- One line for each app and link. "Kiran" and "kiran" are the same link. Days are India's.
create or replace view installs.by_link with (security_invoker = true) as
select
  app,
  case
    when lower(source) = 'google-play' and lower(medium) = 'organic' then '(no link)'
    when source = '' then '(no link)'
    else lower(source)
  end as link,
  lower(campaign) as campaign,
  count(*) as installs,
  count(*) filter (where installed_on = (now() at time zone 'Asia/Kolkata')::date) as today,
  count(*) filter (where installed_on > (now() at time zone 'Asia/Kolkata')::date - 7) as last_7_days,
  min(installed_on) as first_install,
  max(installed_on) as last_install
from installs.counted
group by 1, 2, 3;
