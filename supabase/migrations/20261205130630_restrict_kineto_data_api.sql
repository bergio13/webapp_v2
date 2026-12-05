-- Deploy Kineto with a server-only Supabase credential before applying.
-- Kineto authenticates users in Flask. Its tables do not need browser access.
begin;

set local lock_timeout = '5s';

alter table public.users enable row level security;
alter table public.tokens enable row level security;
alter table public.lista enable row level security;
alter table public.friends enable row level security;
alter table public.watchlists enable row level security;
alter table public.watchlist_items enable row level security;
alter table public.movie_catalog enable row level security;
alter table public.tv_season_catalog enable row level security;

drop policy if exists "Allow public all on movie_catalog" on public.movie_catalog;
drop policy if exists "Allow public all on tv_season_catalog" on public.tv_season_catalog;

revoke all privileges on table
    public.users,
    public.tokens,
    public.lista,
    public.friends,
    public.watchlists,
    public.watchlist_items,
    public.movie_catalog,
    public.tv_season_catalog
from public, anon, authenticated;

revoke all privileges on sequence
    public.users_id_seq,
    public.tokens_id_seq,
    public.lista_lista_id_seq,
    public.friends_friend_id_seq,
    public.watchlists_id_seq,
    public.watchlist_items_id_seq
from public, anon, authenticated;

alter default privileges for role postgres in schema public
    revoke all privileges on tables from public, anon, authenticated;
alter default privileges for role postgres in schema public
    revoke all privileges on sequences from public, anon, authenticated;

do $$
begin
    if not exists (
        select 1 from pg_roles where rolname = 'service_role' and rolbypassrls
    ) then
        raise exception 'service_role must be able to access the RLS-protected backend tables';
    end if;

    if exists (
        select 1
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        cross join (values ('anon'), ('authenticated')) as client_role(name)
        where n.nspname = 'public'
          and c.relkind in ('r', 'p')
          and has_table_privilege(
              client_role.name, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
          )
    ) then
        raise exception 'A client role still has table privileges in the public schema';
    end if;

    if exists (
        select 1
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        cross join (values ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE')) as required(privilege)
        where n.nspname = 'public'
          and c.relkind in ('r', 'p')
          and not has_table_privilege('service_role', c.oid, required.privilege)
    ) then
        raise exception 'service_role is missing a privilege required by the backend';
    end if;

    if exists (
        select 1
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'public' and c.relkind = 'S'
          and (
              not has_sequence_privilege('service_role', c.oid, 'USAGE')
              or has_sequence_privilege('anon', c.oid, 'USAGE, SELECT, UPDATE')
              or has_sequence_privilege('authenticated', c.oid, 'USAGE, SELECT, UPDATE')
          )
    ) then
        raise exception 'Sequence access does not match the backend-only configuration';
    end if;
end
$$;

commit;
