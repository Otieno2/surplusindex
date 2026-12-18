# Supabase setup

1. Create a Supabase project in your own account.
2. Open SQL Editor and run the migration in `migrations/202612180001_initial_schema.sql`.
3. Add source rows for the marketplaces the scraper currently supports.
4. Create your owner account in Authentication, disable public sign-ups, and add that account to `public.admin_users` using the SQL in `../admin/README.md`.
5. Keep the project URL and public anon/publishable key in frontend environment variables. Keep the service-role/secret key only in trusted server-side environments such as GitHub Actions secrets.

## Security model

- Row Level Security is enabled on all application tables.
- Anonymous users can only read records explicitly marked public and belonging to enabled sources.
- Only allowlisted authenticated administrators can access operational tables or mutate data.
- The Python ingestion pipeline will use a server-side service-role credential; it must never be shipped to either frontend.

## Data model

- `sources`: supported marketplace/source registry.
- `listings`: stable identity and latest known state for an auction or indexed hardware model.
- `listing_observations`: one daily observation per listing, preserving price/status history.
- `scraper_runs`: operational history for scraper monitoring.
- `admin_users`: administrator allowlist.

The current repository also keeps its JSON/CSV files and ITAD aggregate history archive. Database ingestion will be introduced as a separate pipeline step so the existing static build remains functional during migration.
