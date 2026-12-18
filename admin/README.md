# SurplusIndex Admin

A separately deployable React application for private SurplusIndex operations.

## Local development

```bash
cd admin
npm install
cp .env.example .env.local
# Set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in .env.local
npm run dev
```

## Separate deployment

Deploy this directory as its own project (for example, a separate Cloudflare Pages project or Vercel project). Set the build command to `npm run build`, the output directory to `dist`, and the root directory to `admin`.

Configure these public client settings in the deployment environment:

- `VITE_SUPABASE_URL`
- `VITE_SUPABASE_PUBLISHABLE_KEY` (or the Supabase publishable key)

Never configure a Supabase service-role or secret key in this frontend. The browser application relies on Supabase Auth and database Row Level Security for authorization.

## Administrator provisioning

1. Create the owner account in Supabase Authentication.
2. Disable public sign-ups in Supabase Auth settings.
3. After the account exists, add it to the allowlist using the SQL Editor:

```sql
insert into public.admin_users (user_id, role)
select id, 'admin'
from auth.users
where email = 'YOUR-ADMIN-EMAIL'
on conflict (user_id) do update set role = 'admin';
```

4. The dashboard checks the allowlist after sign-in. Database policies independently enforce the same authorization; hiding UI controls is not a security boundary.

## Current scope

- Password-based administrator sign-in.
- Allowlist verification.
- Overview counts, recent scraper activity, and listing visibility/status controls.
- Listing and scraper-run inspection.

The database migration in `../supabase/migrations` must be applied before connecting this application.
