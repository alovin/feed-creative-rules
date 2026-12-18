# feed-creative-rules

Turn a product feed into creative-ready rows — locally, with no account and
no API key.

Hosted creative-automation platforms bind a design template to your product
feed: discounts are calculated per SKU, promo badges appear only while a sale
is running, designs are assigned to product groups, and prices are formatted
per market. This tool is that decision layer as a zero-dependency Python CLI:
feed in, enriched feed out. Your image renderer (or ad platform feed) then
consumes `display_price`, `badges` and `template` per product.

## Usage

```bash
python3 feed_creative_rules.py examples/feed.csv examples/rules.json --date 2026-12-20
python3 feed_creative_rules.py feed.json rules.json --format csv > enriched.csv
python3 feed_creative_rules.py feed.csv rules.json --strict   # exit 1 on any data issue
```

Exit codes: `0` ok, `1` issues found under `--strict`, `2` unreadable input.

## Feed format

CSV or JSON list. Recognised fields: `id`, `title`, `price`, `sale_price`,
`currency`, `category`, `brand`, `stock`, `image_url`, `sale_start`,
`sale_end` (dates as `YYYY-MM-DD`). Prices may be plain numbers or strings
like `$1,299.00`, `49,90 €`, `CHF 49.90` — decimal commas and thousands
separators are handled, and a currency found in the price string is used when
the `currency` field is empty.

## Rules format

```json
{
  "default_template": "standard",
  "badges": [
    {"badge": "-{discount}%", "when": {"min_discount": 10, "sale_active": true}},
    {"badge": "SALE", "when": {"on_sale": true}},
    {"badge": "OUT OF STOCK", "when": {"in_stock": false}}
  ],
  "templates": [
    {"template": "electronics-dark", "when": {"category_in": ["electronics"]}},
    {"template": "premium", "when": {"price_gte": 500}}
  ]
}
```

- Badges: every matching rule applies, in file order. `{discount}` is replaced
  with the computed whole-percent discount.
- Templates: first matching rule wins, otherwise `default_template`.
- Conditions (all present must hold): `min_discount`, `max_discount`,
  `category_in`, `brand_in`, `currency_in`, `in_stock`, `on_sale`,
  `sale_active` (the `--date` falls inside `sale_start`/`sale_end`; rows
  without sale dates never match `sale_active: true`), `price_gte`,
  `price_lte` (against the effective/sale price), `title_contains`.
  Unknown conditions are an error, not silently ignored.

## Output

Each product gains: `discount_pct`, `badges`, `template`, `display_price`
(formatted for its currency — EUR `49,90 €`, CHF `CHF 49.90`, USD `$49.90`,
JPY/KRW zero decimals), `display_original_price` (only when on sale),
`in_stock`, and `issues`. Data problems — missing id/title/image, duplicate
ids, sale price above price, negative or unparsable prices — are reported per
row (and in the JSON `issues` list) instead of producing broken creatives.

## Scope

This is the rules/enrichment layer only: no image rendering, no feed hosting,
no ad-platform upload, no campaign or bidding logic.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Inspiration

Clean-room reimplementation of the core idea behind
[G-MOS](https://www.producthunt.com/products/g-mos) (Product Hunt #1 on
2026-12-16): self-updating ad creatives from a product feed, with automatic
discounts, conditional promo badges and per-group designs. All code here is
original; no G-MOS code, copy or brand assets are used.

## License

MIT — see [LICENSE](LICENSE).
