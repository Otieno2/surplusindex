import { useEffect, useMemo, useState, type FormEvent } from "react";
import { createClient, type Session, type SupabaseClient } from "@supabase/supabase-js";

type Listing = {
  id: string;
  title: string;
  status: string;
  visibility: string;
  current_price: number | null;
  currency: string | null;
  last_observed_at: string;
};

type ScraperRun = {
  id: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  records_seen: number;
  error_summary: string | null;
};

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const supabaseKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY as string | undefined;
const configured = Boolean(supabaseUrl && supabaseKey);
const supabase: SupabaseClient | null = configured
  ? createClient(supabaseUrl!, supabaseKey!, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    })
  : null;

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [section, setSection] = useState<"overview" | "listings" | "runs">("overview");
  const [listings, setListings] = useState<Listing[]>([]);
  const [runs, setRuns] = useState<ScraperRun[]>([]);
  const [counts, setCounts] = useState({ listings: 0, active: 0, runs: 0 });
  const [authorized, setAuthorized] = useState<boolean | null>(null);

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession);
      setAuthorized(null);
      setError("");
    });
    return () => data.subscription.unsubscribe();
  }, []);

  const user = useMemo(() => session?.user ?? null, [session]);

  useEffect(() => {
    if (!supabase || !user) {
      setAuthorized(null);
      return;
    }
    let cancelled = false;
    async function verifyAdmin() {
      const { data, error: queryError } = await supabase!
        .from("admin_users").select("role").eq("user_id", user!.id).maybeSingle();
      if (cancelled) return;
      if (queryError || !data) {
        setAuthorized(false);
        setError("This account is not on the SurplusIndex administrator allowlist.");
        return;
      }
      setAuthorized(true);
    }
    void verifyAdmin();
    return () => { cancelled = true; };
  }, [user]);

  async function loadDashboard() {
    if (!supabase || !user || authorized !== true) return;
    const [allListings, activeListings, recentRuns, listingRows, runRows] = await Promise.all([
      supabase.from("listings").select("id", { count: "exact", head: true }),
      supabase.from("listings").select("id", { count: "exact", head: true }).eq("status", "active"),
      supabase.from("scraper_runs").select("id", { count: "exact", head: true }),
      supabase.from("listings").select("id,title,status,visibility,current_price,currency,last_observed_at").order("last_observed_at", { ascending: false }).limit(100),
      supabase.from("scraper_runs").select("id,status,started_at,finished_at,records_seen,error_summary").order("started_at", { ascending: false }).limit(20),
    ]);
    const failed = [allListings, activeListings, recentRuns, listingRows, runRows].find((item) => item.error);
    if (failed?.error) {
      setError(failed.error.message);
      return;
    }
    setCounts({
      listings: allListings.count ?? 0,
      active: activeListings.count ?? 0,
      runs: recentRuns.count ?? 0,
    });
    setListings((listingRows.data ?? []) as Listing[]);
    setRuns((runRows.data ?? []) as ScraperRun[]);
  }

  useEffect(() => {
    if (authorized === true) void loadDashboard();
  }, [authorized]);

  async function signIn(event: FormEvent) {
    event.preventDefault();
    if (!supabase) return;
    setBusy(true);
    setError("");
    const { error: signInError } = await supabase.auth.signInWithPassword({ email, password });
    if (signInError) setError(signInError.message);
    setBusy(false);
  }

  async function signOut() {
    await supabase?.auth.signOut();
    setSession(null);
    setAuthorized(null);
  }

  async function updateListing(id: string, patch: Partial<Pick<Listing, "status" | "visibility">>) {
    if (!supabase) return;
    const { error: updateError } = await supabase.from("listings").update(patch).eq("id", id);
    if (updateError) setError(updateError.message);
    else await loadDashboard();
  }

  if (!configured) {
    return <main className="center"><section className="panel"><p className="eyebrow">SURPLUSINDEX / ADMIN</p><h1>Configuration required</h1><p>Add <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_PUBLISHABLE_KEY</code> to this deployment's environment variables.</p><p className="muted">Never add a service-role key to this application.</p></section></main>;
  }

  if (!session) {
    return <main className="center"><form className="panel login" onSubmit={signIn}><p className="eyebrow">SURPLUSINDEX / PRIVATE CONSOLE</p><h1>Administrator sign in</h1><p className="muted">Access is restricted to accounts explicitly added by the project owner.</p><label>Email<input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required /></label><label>Password<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>{error && <p className="error">{error}</p>}<button disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button></form></main>;
  }

  if (authorized === false) {
    return <main className="center"><section className="panel"><p className="eyebrow">ACCESS RESTRICTED</p><h1>Administrator access required</h1><p>{error}</p><button className="secondary" onClick={signOut}>Sign out</button></section></main>;
  }

  if (authorized !== true) {
    return <main className="center"><section className="panel"><p className="eyebrow">SURPLUSINDEX / ADMIN</p><h1>Verifying access…</h1></section></main>;
  }

  return <div className="shell">
    <aside className="sidebar"><div className="brand">SurplusIndex<span>ADMIN</span></div><nav><button className={section === "overview" ? "selected" : ""} onClick={() => setSection("overview")}>Overview</button><button className={section === "listings" ? "selected" : ""} onClick={() => setSection("listings")}>Listings</button><button className={section === "runs" ? "selected" : ""} onClick={() => setSection("runs")}>Scraper runs</button></nav><div className="side-bottom"><span>{user?.email}</span><button className="secondary" onClick={signOut}>Sign out</button></div></aside>
    <main className="content"><header><div><p className="eyebrow">CONTROL CENTRE</p><h1>{section === "overview" ? "Overview" : section === "listings" ? "Listings" : "Scraper runs"}</h1></div><button className="secondary" onClick={() => void loadDashboard()}>Refresh data</button></header>
      {error && <p className="error notice">{error}</p>}
      {section === "overview" && <><div className="stats"><article className="stat"><span>Total records</span><strong>{counts.listings.toLocaleString()}</strong></article><article className="stat"><span>Active records</span><strong>{counts.active.toLocaleString()}</strong></article><article className="stat"><span>Scraper runs</span><strong>{counts.runs.toLocaleString()}</strong></article></div><section className="panel"><h2>Recent scraper activity</h2><RunTable runs={runs.slice(0, 8)} /></section></>}
      {section === "listings" && <section className="panel"><h2>Latest observed records</h2><div className="table-wrap"><table><thead><tr><th>Listing</th><th>Price</th><th>Status</th><th>Visibility</th><th>Last observed</th><th>Actions</th></tr></thead><tbody>{listings.map((item) => <tr key={item.id}><td>{item.title}</td><td>{item.current_price == null ? "—" : `${item.currency ?? ""} ${Number(item.current_price).toLocaleString()}`}</td><td>{item.status}</td><td>{item.visibility}</td><td>{new Date(item.last_observed_at).toLocaleString()}</td><td className="actions"><button className="small secondary" onClick={() => void updateListing(item.id, { visibility: item.visibility === "public" ? "private" : "public" })}>{item.visibility === "public" ? "Hide" : "Publish"}</button><button className="small secondary" onClick={() => void updateListing(item.id, { status: item.status === "active" ? "unknown" : "active" })}>{item.status === "active" ? "Mark unknown" : "Mark active"}</button></td></tr>)}</tbody></table></div></section>}
      {section === "runs" && <section className="panel"><h2>Scraper run history</h2><RunTable runs={runs} /></section>}
    </main>
  </div>;
}

function RunTable({ runs }: { runs: ScraperRun[] }) {
  if (!runs.length) return <p className="muted">No scraper runs have been recorded yet.</p>;
  return <div className="table-wrap"><table><thead><tr><th>Started</th><th>Status</th><th>Records seen</th><th>Finished</th><th>Details</th></tr></thead><tbody>{runs.map((run) => <tr key={run.id}><td>{new Date(run.started_at).toLocaleString()}</td><td><span className={`status ${run.status}`}>{run.status}</span></td><td>{run.records_seen}</td><td>{run.finished_at ? new Date(run.finished_at).toLocaleString() : "—"}</td><td>{run.error_summary || "—"}</td></tr>)}</tbody></table></div>;
}
