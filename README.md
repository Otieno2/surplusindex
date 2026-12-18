# SurplusIndex

**Automated liquidation price tracker and IT hardware market index.**

Source-backed market intelligence for government surplus auctions, authorized retail-liquidation listings, and used enterprise hardware asking prices.

## Architecture

```
surplusindex/
├── scrapers/                # Data collection (BeautifulSoup + Playwright)
│   ├── base_scraper.py      # Abstract base with rate-limiting & anti-detection
│   ├── pallet_scraper.py    # Track 1: Liquidation pallet auctions
│   ├── itad_scraper.py      # Track 2: IT hardware pricing ("Blue Book")
│   └── demo_data.py         # Realistic synthetic data generator
├── generators/              # Static site generation
│   ├── site_generator.py    # Jinja2 → 500+ static HTML pages
│   ├── llm_summarizer.py    # Minimal text (15% page weight, data-anchored)
│   └── similarity_checker.py # Cosine similarity < 40% enforcement
├── templates/               # Tailwind CSS dashboard-style templates
│   ├── base.html            # Base layout with Chart.js + sortable tables
│   ├── index.html           # Homepage dashboard
│   ├── pallet_listing.html  # Individual pallet auction page
│   ├── itad_listing.html    # Individual hardware price page
│   ├── pallet_index.html    # Pallet category index
│   └── itad_index.html      # Hardware category index
├── .github/workflows/
│   └── daily_build.yml      # Daily automated scrape → build → deploy
├── main.py                  # CLI entry point
└── data/                    # Scraped data (CSV + JSON)
```

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Build a local demonstration using synthetic data
python main.py demo

# Collect real source data and build the production site
python main.py build

# Or run the production pipeline step by step:
python main.py scrape                 # Live data only; never substitutes demo records
python main.py generate               # Build static HTML pages from saved records
python main.py check                  # Verify page similarity

# Synthetic records are available only when explicitly requested:
python main.py scrape --demo
python main.py build --demo

# Serve locally
cd output && python -m http.server 8000
```

## Data provenance and production safeguards

- Live scraping never silently falls back to synthetic/demo records.
- A failed feed may reuse its previous dataset only when the saved provenance confirms that it came from a successful live collection.
- Reused live records are marked **stale** and the generated pages display a freshness warning.
- Unverified or demo records are cleared from a feed that has no verified live history.
- A live run with no fresh records from either feed fails instead of publishing a misleadingly fresh site.
- Explicit demo builds are labelled **DEMO DATA** on every generated page.
- The machine-readable provenance report is published at `/api/data-status.json` and included in `/api/build-report.json`.

Do not present demo data as real market quotes. Verify live source listings before using prices to make purchasing decisions.

### Live marketplace source configuration

SurplusIndex separates the public-sector auction feed from retail liquidation pallets and hardware price observations. The collectors must only use sources that authorize this specific collection and public-display use.

- GSA Auctions remains the current government-surplus source. Its records are counted separately and are never presented as liquidation pallets.
- Automated crawling of Liquidation.com is disabled because its User Agreement prohibits spiders, crawlers, robots, and data-mining.
- DirectLiquidation automated collection is disabled pending written permission or an approved data feed. Publicly viewable listing pages do not, by themselves, grant permission to crawl or republish them.
- PC Liquidations automated access is disabled because its current site terms require a separate written agreement for non-browser access.
- ServerMonkey collection is disabled while the current requests receive HTTP 403. SurplusIndex does not attempt to bypass access restrictions.
- eBay Browse API use for the external price index is disabled by default. It must not be enabled unless eBay has specifically authorized this use in writing; ordinary API credentials alone are not treated as permission.

### Authorized supplier imports

Use the CSV templates in `partner_feeds/`:

- `pallet_listings.csv` accepts authorized liquidation-lot exports with a stable source ID, source URL, observed price type, currency, and timestamp.
- `hardware_price_observations.csv` accepts authorized hardware listing observations with exact model identity and asking-price evidence.

The importer rejects rows that lack public-display authorization, source identifiers, HTTPS listing URLs, timezone-aware observation timestamps, valid prices, or USD currency. It does not infer quantity, condition, MSRP, or completed-sale prices. The templates contain headers only and create no listings.

Only commit partner records when the provider's agreement permits public display and redistribution through SurplusIndex. Do not place confidential supplier data or private contract details in this public repository. See [partner feed instructions](partner_feeds/README.md) for the column definitions.

The machine-readable `/api/data-status.json` report includes a separate `record_breakdown` for government-surplus and liquidation-pallet listings. A non-zero government-surplus count does not imply that any liquidation pallets have been collected.
## Content Strategy: Data-to-LLM Ratio

Pages prioritize useful source-backed market data, clear methodology, and original analysis. Similarity checks are a quality-control signal; they do not guarantee search ranking or policy compliance:

| Content Type | Target Weight | Implementation |
|---|---|---|
| Structured numerical data | 55% | Sortable tables, price charts, spread calculations |
| Template chrome | 30% | Navigation, layout, Chart.js visualizations |
| LLM-generated text | 15% | 2-3 sentence data-anchored summaries only |

### Anti-Duplicate Measures

- **Cosine similarity checker** ensures no two pages exceed 40% similarity
- **Deterministic randomization** varies summary phrasing per page using content-based seeds
- **Unique data per page** — each page features different comparison sets, charts, and metrics

## Tracks

### Track 1: Government Surplus Browser

The current live dataset is collected from the public GSA Auctions feed. Government auction lots are kept separate from retail liquidation pallets.

**Metrics per listing:**
- Published auction status and high bid
- Published auction end date
- Agency and pickup/property location where supplied
- Direct link to the original GSA auction record
- Browse category derived from listing title/description; this is not a verified condition assessment

The GSA API does not provide retail MSRP for these lots, so SurplusIndex does not calculate retail discounts or liquidation spreads from government bids.

SurplusIndex records an initial live observation and later changes to the published high bid, auction status, end date, reserve, or bid increment. Unchanged daily checks are not duplicated. The compact event archive is published at `/api/gsa-auction-history.json` and is retained in `data/gsa_auction_history.json`.

### Track 2: Liquidation Pallet Listings

A separate feed for retail liquidation lots and pallets. Government surplus lots are never counted as liquidation pallets. The collector remains empty until SurplusIndex has an authorized supplier feed or written permission for the relevant data collection and public display.

### Track 3: ITAD Hardware Asking Price Index

ITAD means **IT Asset Disposition**: the process of securely wiping, refurbishing, reselling, recycling, or responsibly disposing of an organisation's retired IT equipment. SurplusIndex's ITAD track is a source-backed index of current asking prices for identifiable used enterprise hardware such as servers, networking gear, GPUs, memory, and storage systems. It is not a completed-sales valuation service.

**Metrics per model:**
- Median asking price across matching active listings
- Observed minimum and maximum asking prices
- Number of matching listings and sources
- Individual listing titles, conditions, and source links
- Last collection timestamp
- Daily median asking-price history, built only from successful live collections

A history point is recorded once per UTC day for each model observed in a successful live collection. Repeated collections on the same UTC day update that day's point; they do not create duplicate daily points. The independent `data/itad_price_history.json` archive preserves a model's history when it temporarily disappears from the active-listings dataset. The archive accepts only records marked with live provenance; synthetic/demo history is never copied into it. The project retains up to 365 daily points per model and displays the latest 180.

MSRP, depreciation, bulk pricing, completed-sale value, and market demand are not shown unless the project adds reliable source data for those fields. Prices in non-USD currencies are excluded from the USD index rather than combined without dated exchange-rate conversion.

## Monetization Strategy

SurplusIndex prioritizes revenue streams that match its actual user intent: finding surplus auctions and comparing used enterprise hardware prices.

### Verified affiliate programmes

| Revenue channel | Programme | Published earning event | Integration status |
|---|---|---|---|
| Auction referrals | Liquidation.com Affiliate via Commission Junction (CJ) | $1 per unique bid; $25 per buyer transaction; $25 per seller transaction | Link configuration supported; publisher approval and tracking URL required |
| Used enterprise hardware | eBay Partner Network (EPN) | Variable commission on qualifying transactions, according to the current rate card | Browse API campaign support implemented; EPN approval and campaign credentials required |

Commission figures are published programme terms, not guaranteed earnings. Rates, qualifying events, attribution rules, eligibility, and payment terms are controlled by each network and may change.

### Additional revenue experiments

These are product hypotheses, not active partnerships or confirmed revenue sources:

- Premium price alerts and watchlists for selected hardware models or auction categories.
- Paid market reports based on SurplusIndex's own aggregated calculations and appropriately licensed data.
- Buyer/seller introductions, only after direct partner agreements define consent, lead handling, and referral fees.
- A paid data/API tier, subject to source licensing and redistribution rights.

Do not sell raw third-party listing feeds or imply that SurplusIndex is an auction operator. Any paid data product must respect the source's terms and distinguish asking prices from completed-sale values.

### Affiliate transparency

Affiliate links must be generated by the relevant programme after approval. SurplusIndex must not fabricate tracking parameters or silently redirect visitors. Each affiliate placement carries a clear disclosure, and affiliate links use `rel="sponsored nofollow"`.

## Deployment

### GitHub Pages (Free)

The GitHub Actions workflow runs daily at 3:00 AM UTC:

1. Runs Python scrapers to fetch fresh prices
2. Generates static HTML pages with absolute canonical URLs
3. Creates an absolute-URL sitemap and a `robots.txt` sitemap reference
4. Runs automated tests and the similarity check
5. Deploys to GitHub Pages

By default, the workflow derives the project URL from the GitHub repository owner and name. For a configured custom domain, add a repository variable named `SURPLUSINDEX_SITE_URL` with the full canonical URL (for example, `https://surplusindex.example`, without a trailing slash). Configure the custom domain and DNS in GitHub Pages separately.

### Manual Trigger

You can trigger a build manually from the Actions tab with options for demo data and pallet count.

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `OPENAI_API_KEY` | No | Optional for pallet summaries; hardware price summaries remain deterministic |
| `EBAY_CLIENT_ID` | No | eBay Developer application client ID for Browse API listing data |
| `EBAY_CLIENT_SECRET` | No | eBay Developer application client secret |
| `EBAY_CAMPAIGN_ID` | No | Your 10-digit eBay Partner Network campaign ID; enables returned affiliate listing URLs |
| `LIQUIDATION_AFFILIATE_URL` | No | Publisher-generated Liquidation.com/CJ tracking destination; enables the disclosed referral CTA on Liquidation.com auction pages |

## License

MIT

## Live scraper sources

The currently populated live feed is GSA Auctions, which supplies government-surplus auction records. Automated collection from retail liquidation and used-hardware marketplaces is disabled pending an authorized feed or written permission. The authorized supplier CSV importer is available for partners that grant public-display and historical-retention rights. eBay Browse API use for external price-index data is disabled by default and requires specific written authorization; API credentials alone do not enable it.

Install the Playwright browser before live runs:

```bash
python -m playwright install chromium
```

The GSA collector reads `GSA_API_KEY` when supplied and otherwise uses the public demo key subject to the published GSA API limits. The eBay variables above are retained for configuration reference, but external eBay price-index collection is disabled unless the separate written-use approval flag is explicitly enabled.

For Liquidation.com referrals, first apply through Commission Junction and wait for programme approval. Store the publisher-generated tracking destination in the GitHub Actions secret `LIQUIDATION_AFFILIATE_URL`. The build only displays the referral CTA when this secret is configured; the original auction record remains separately accessible. Do not place a guessed URL or an ordinary non-tracking URL in this secret.

The browser fallback renders public JavaScript pages when a normal request is blocked or incomplete; it does not solve CAPTCHAs, defeat authentication, or evade access controls.


## Condition-aware hardware price comparison

Each observed listing retains the seller's original condition text and also receives a conservative comparison group: new, open box, refurbished, used, for parts, unspecified, or other. Hardware detail pages show a median and observed range for each group so unlike conditions are not silently treated as equivalent.

The headline model median and historical chart still cover all matching listings to preserve continuity with earlier data. Their labels explicitly say "all-condition"; changes in the mix of used and refurbished listings can move that overall figure even when within-condition prices stay stable. Use the condition breakdown for like-for-like comparisons. Unrecognized condition labels remain "Other" rather than being guessed.


## Generated-page similarity validation

The similarity check compares listing-specific content rather than repeated interface elements. Shared metric cards, navigation, charts, financing/auction calls to action, and related-listing blocks are excluded from the comparison while remaining visible on the website. Known deterministic fallback summaries are also excluded; custom source descriptions and non-template summaries remain eligible. Exact duplicate core content continues to fail the check.


## ServerMonkey hardware source

The server scraper reads the public Dell rack-server model catalogue and follows an exact matching model link to its product page. It only accepts identifiable product-configuration cards whose title matches every tracked model token. Where the seller labels a value as a starting price, the observation is marked `configuration_starting_price` and shown as such on the detail page; these are not guaranteed full-system quotes. ServerMonkey describes this part of its catalogue as refurbished unless a listing says otherwise. A 403 from the automated runner remains an access failure, not something the scraper attempts to bypass.


## Safe manual build validation

The GitHub Actions workflow supports manual validation without publishing or changing tracked data. On a manual run, `deploy_site` defaults to `false`; the generated Pages artifact can be inspected without deploying it, and the scraped JSON/CSV files are not committed. Set `use_demo_data=false` to exercise live sources. Set `allow_similarity_warnings=true` only when you want the build to continue and preserve its artifact/logs after a similarity warning. A manual deployment requires an explicit `deploy_site=true`, and demo-data runs are blocked from both deployment and data commits. Scheduled builds retain their existing deploy-and-track behavior.


## Build diagnostics on similarity failures

The production workflow preserves an inspection artifact after static-site generation even when the similarity gate fails. It includes the generated HTML, the similarity-check log, and a JSON report containing every violating page pair and its score. The 40% gate remains enforced; the artifact makes failures inspectable without publishing the site. The inspection artifact is retained for 14 days.


## Search indexing for thin government auction records

GSA auction detail pages are indexed only when the source provides at least 100 characters of lot-specific description or inspection/removal instructions. Short or missing source narratives remain visible through the site's category pages, but receive a `noindex, follow` directive and are omitted from the XML sitemap. The similarity gate evaluates indexable pages only and reports noindex/unscored pages separately; it does not turn thin source records into artificial unique content. The 100-character rule is a conservative publishing threshold for this project, not a claim about a search engine's ranking formula.
