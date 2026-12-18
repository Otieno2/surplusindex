-- SurplusIndex initial database schema
-- Apply in Supabase SQL Editor. Keep service-role credentials server-side only.

create extension if not exists pgcrypto;

-- Keep SECURITY DEFINER authorization helpers outside the exposed API schema.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;
grant usage on schema private to authenticated;

create table if not exists public.sources (
    id uuid primary key default gen_random_uuid(),
    slug text not null unique,
    name text not null,
    source_type text not null default 'marketplace',
    base_url text,
    is_enabled boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.listings (
    id uuid primary key default gen_random_uuid(),
    source_id uuid not null references public.sources(id),
    source_listing_id text not null,
    record_kind text not null check (record_kind in ('auction', 'hardware_model')),
    title text not null,
    description text,
    canonical_url text,
    status text not null default 'active'
        check (status in ('active', 'removed', 'sold', 'unknown')),
    visibility text not null default 'public'
        check (visibility in ('public', 'private')),
    current_price numeric(14,2),
    currency char(3),
    first_seen_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    last_observed_at timestamptz not null default now(),
    source_data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (source_id, record_kind, source_listing_id)
);

create index if not exists listings_public_status_idx
    on public.listings (visibility, status, last_observed_at desc);
create index if not exists listings_source_idx
    on public.listings (source_id, record_kind);
create index if not exists listings_source_data_gin_idx
    on public.listings using gin (source_data);

create table if not exists public.listing_observations (
    id uuid primary key default gen_random_uuid(),
    listing_id uuid not null references public.listings(id) on delete cascade,
    observed_on date not null default ((now() at time zone 'utc')::date),
    observed_at timestamptz not null default now(),
    price numeric(14,2),
    currency char(3),
    status text check (status in ('active', 'removed', 'sold', 'unknown')),
    metrics jsonb not null default '{}'::jsonb,
    source_data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (listing_id, observed_on)
);

create index if not exists listing_observations_history_idx
    on public.listing_observations (listing_id, observed_at desc);

create table if not exists public.scraper_runs (
    id uuid primary key default gen_random_uuid(),
    source_id uuid references public.sources(id),
    run_key text,
    status text not null check (status in ('running', 'success', 'partial', 'failed')),
    started_at timestamptz not null default now(),
    finished_at timestamptz,
    records_seen integer not null default 0,
    records_inserted integer not null default 0,
    records_updated integer not null default 0,
    error_summary text,
    metadata jsonb not null default '{}'::jsonb
);

create index if not exists scraper_runs_started_idx
    on public.scraper_runs (started_at desc);

create table if not exists public.admin_users (
    user_id uuid primary key references auth.users(id) on delete cascade,
    role text not null default 'admin' check (role in ('admin', 'operator')),
    created_at timestamptz not null default now()
);

create or replace function private.is_surplusindex_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $
    select (select auth.uid()) is not null
       and exists (
            select 1
            from public.admin_users au
            where au.user_id = (select auth.uid())
       );
$;

alter table public.sources enable row level security;
alter table public.listings enable row level security;
alter table public.listing_observations enable row level security;
alter table public.scraper_runs enable row level security;
alter table public.admin_users enable row level security;

-- Public visitors can read enabled sources and explicitly public records.
create policy "Public can read enabled sources"
    on public.sources for select
    to anon, authenticated
    using (is_enabled = true);

create policy "Public can read public listings"
    on public.listings for select
    to anon, authenticated
    using (
        visibility = 'public'
        and exists (
            select 1 from public.sources s
            where s.id = source_id and s.is_enabled = true
        )
    );

create policy "Public can read observations for public listings"
    on public.listing_observations for select
    to anon, authenticated
    using (
        exists (
            select 1 from public.listings l
            join public.sources s on s.id = l.source_id
            where l.id = listing_id
              and l.visibility = 'public'
              and s.is_enabled = true
        )
    );

-- Only allowlisted administrators can inspect or mutate operational data.
create policy "Admins can manage sources"
    on public.sources for all
    to authenticated
    using ((select private.is_surplusindex_admin()))
    with check ((select private.is_surplusindex_admin()));

create policy "Admins can manage listings"
    on public.listings for all
    to authenticated
    using ((select private.is_surplusindex_admin()))
    with check ((select private.is_surplusindex_admin()));

create policy "Admins can manage observations"
    on public.listing_observations for all
    to authenticated
    using ((select private.is_surplusindex_admin()))
    with check ((select private.is_surplusindex_admin()));

create policy "Admins can manage scraper runs"
    on public.scraper_runs for all
    to authenticated
    using ((select private.is_surplusindex_admin()))
    with check ((select private.is_surplusindex_admin()));

create policy "Admins can read admin allowlist"
    on public.admin_users for select
    to authenticated
    using ((select private.is_surplusindex_admin()));

create policy "Admins can manage admin allowlist"
    on public.admin_users for all
    to authenticated
    using ((select private.is_surplusindex_admin()))
    with check ((select private.is_surplusindex_admin()));

-- Audit trail for administrative changes.
create table if not exists public.admin_audit_logs (
    id uuid primary key default gen_random_uuid(),
    actor_id uuid references auth.users(id) on delete set null,
    action text not null,
    entity_table text not null,
    entity_id uuid,
    before_data jsonb,
    after_data jsonb,
    created_at timestamptz not null default now()
);

create index if not exists admin_audit_logs_created_idx
    on public.admin_audit_logs (created_at desc);

alter table public.admin_audit_logs enable row level security;

create policy "Admins can read audit logs"
    on public.admin_audit_logs for select
    to authenticated
    using ((select private.is_surplusindex_admin()));

create or replace function private.capture_surplusindex_admin_audit()
returns trigger
language plpgsql
security definer
set search_path = ''
as $
declare
    before_row jsonb;
    after_row jsonb;
    target_id uuid;
begin
    -- Ignore trusted ingestion jobs; audit records are for signed-in admin actions.
    if auth.uid() is null then
        if tg_op = 'DELETE' then return old; end if;
        return new;
    end if;

    if tg_op = 'INSERT' then
        after_row := to_jsonb(new);
        target_id := (after_row ->> 'id')::uuid;
    elsif tg_op = 'UPDATE' then
        before_row := to_jsonb(old);
        after_row := to_jsonb(new);
        target_id := (after_row ->> 'id')::uuid;
    else
        before_row := to_jsonb(old);
        target_id := (before_row ->> 'id')::uuid;
    end if;

    insert into public.admin_audit_logs (
        actor_id, action, entity_table, entity_id, before_data, after_data
    ) values (
        auth.uid(), lower(tg_op), tg_table_name, target_id, before_row, after_row
    );

    if tg_op = 'DELETE' then
        return old;
    end if;
    return new;
end;
$;

create trigger listings_admin_audit
    after insert or update or delete on public.listings
    for each row execute function private.capture_surplusindex_admin_audit();

create trigger sources_admin_audit
    after insert or update or delete on public.sources
    for each row execute function private.capture_surplusindex_admin_audit();

-- Seed only sources already present in the current scraper configuration.
insert into public.sources (slug, name, source_type, base_url)
values
    ('liquidation-com', 'Liquidation.com', 'auction', 'https://www.liquidation.com'),
    ('directliquidation', 'Direct Liquidation', 'auction', 'https://www.directliquidation.com'),
    ('gsa-auctions', 'GSA Auctions', 'government_auction', 'https://gsaauctions.gov'),
    ('pcliquidations', 'PC Liquidations', 'hardware_marketplace', 'https://www.pcliquidations.com'),
    ('servermonkey', 'ServerMonkey', 'hardware_marketplace', 'https://www.servermonkey.com'),
    ('ebay', 'eBay', 'hardware_marketplace', 'https://www.ebay.com')
on conflict (slug) do nothing;

revoke all on function private.is_surplusindex_admin() from public, anon;
grant execute on function private.is_surplusindex_admin() to authenticated;
revoke all on function public.capture_surplusindex_admin_audit() from public, anon, authenticated;

-- Explicit least-privilege grants; RLS controls which rows are visible or mutable.
grant usage on schema public to anon, authenticated;

revoke all on table
    public.sources,
    public.listings,
    public.listing_observations,
    public.scraper_runs,
    public.admin_users,
    public.admin_audit_logs
from public, anon, authenticated;

grant select on
    public.sources,
    public.listings,
    public.listing_observations
to anon, authenticated;

grant select, insert, update, delete on
    public.sources,
    public.listings,
    public.listing_observations,
    public.scraper_runs,
    public.admin_users
to authenticated;

grant select on public.admin_audit_logs to authenticated;
grant execute on function private.is_surplusindex_admin() to authenticated;

revoke all on function private.capture_surplusindex_admin_audit()
    from public, anon, authenticated;

-- Service role bypasses RLS and is intended only for trusted server-side ingestion.
