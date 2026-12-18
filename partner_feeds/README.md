# Authorized partner data imports

SurplusIndex can ingest supplier-provided CSV exports from these two files:

- `pallet_listings.csv` — liquidation lots and pallet listings.
- `hardware_price_observations.csv` — individual hardware model asking-price observations.

Only add rows when the provider has authorized SurplusIndex to display the listing information publicly. The authorization columns are an internal acceptance check; they are not a substitute for a contract or permission from the data owner. Do not add private or confidential exports to this public repository.

## Pallet listing columns

| Column | Required | Meaning |
|---|---|---|
| `source` | Yes | Provider or marketplace name |
| `source_listing_id` | Yes | Stable ID assigned by the provider |
| `title` | Yes | Original listing title |
| `source_url` | Yes | HTTPS link to the original listing |
| `category` | Yes | Provider category or a broad browse category |
| `price_type` | Yes | `asking_price` or `current_bid` |
| `price` | Yes | The published price in the stated currency |
| `price_currency` | Yes | Must be `USD` for the current dashboard |
| `total_msrp` | No | Only when the provider explicitly publishes it |
| `number_of_items` | No | Only when the listing publishes a quantity |
| `condition` | No | Source's exact condition wording |
| `num_bids` | No | Published bid count, if available |
| `end_time` | No | Published close time, if applicable |
| `observed_at` | Yes | ISO-8601 timestamp with timezone |
| `affiliate_url` | No | Publisher-generated tracking URL, only after approval |
| `authorized_for_publication` | Yes | Set to `true` only after public display is permitted |
| `authorization_reference` | Yes | Internal reference to the applicable written permission/feed agreement |

## Hardware observation columns

| Column | Required | Meaning |
|---|---|---|
| `source` | Yes | Authorized provider name |
| `source_listing_id` | Yes | Stable product/listing ID |
| `model` | Yes | Exact hardware model identifier |
| `component_type` | Yes | Category such as `servers`, `networking`, or `storage` |
| `title` | Yes | Original product/listing title |
| `listing_url` | Yes | HTTPS link to the source listing |
| `price` | Yes | Published asking price |
| `currency` | Yes | Must be `USD` for the current index |
| `condition` | Yes | Source's exact condition wording; use `Unspecified` only if the provider does not state it |
| `observed_at` | Yes | ISO-8601 timestamp with timezone |
| `price_basis` | Yes | Must be `listing_asking_price` |
| `authorized_for_publication` | Yes | Set to `true` only after public display is permitted |
| `authorization_reference` | Yes | Internal reference to the applicable written permission/feed agreement |

## Safeguards

- Rows missing publication authorization, an HTTPS source URL, a valid timestamp, a source listing ID, or a valid USD price are rejected.
- Repeated source/listing IDs are deduplicated.
- Asking prices remain asking prices. They are not completed-sale prices.
- A fixed-price offer is never labelled as an auction bid.
- MSRP, item quantity, condition, and per-unit cost are never inferred.
- Hardware model medians are calculated from the accepted listing observations; condition-specific counts and medians remain visible in the model record.
- The raw CSV files are part of the source-controlled deployment input. Only commit data that the provider permits SurplusIndex to redistribute publicly.

Empty CSV templates do not create listings or price observations. The dashboard remains honestly empty until authorized source rows are supplied.
