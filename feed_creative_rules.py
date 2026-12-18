#!/usr/bin/env python3
"""Turn a product feed into creative-ready rows, locally.

Reads a CSV or JSON product feed plus a small JSON rules file and emits an
enriched feed: computed discount, promo badges whose conditions match
(including sale-date windows), a template assigned by product group, and a
price formatted for the product's currency/market. Rows with data problems
(missing id/title/image, duplicate ids, sale price above price, unparsable
prices) are reported instead of silently producing broken creatives.

Zero dependencies, no account, no API key, no network.
"""
import argparse
import csv
import io
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CURRENCY_FORMATS = {
    # currency: (symbol, position, decimal separator, thousands separator, decimals)
    "USD": ("$", "prefix", ".", ",", 2),
    "GBP": ("£", "prefix", ".", ",", 2),
    "CNY": ("¥", "prefix", ".", ",", 2),
    "EUR": ("€", "suffix", ",", ".", 2),
    "CHF": ("CHF ", "prefix", ".", "'", 2),
    "JPY": ("¥", "prefix", ".", ",", 0),
    "KRW": ("₩", "prefix", ".", ",", 0),
}

SYMBOL_TO_CURRENCY = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₩": "KRW"}


def parse_price(raw):
    """Parse prices like '49.90', '$1,299.00', '49,90 €', 'CHF 49.90'.

    Returns (Decimal amount, currency code or None). Raises ValueError.
    A comma is a decimal separator when it is followed by exactly two
    digits at the end (or when there is no dot); otherwise it is a
    thousands separator.
    """
    if raw is None:
        raise ValueError("missing price")
    if isinstance(raw, (int, float)):
        return Decimal(str(raw)), None
    text = str(raw).strip()
    if not text:
        raise ValueError("empty price")
    currency = None
    match = re.search(r"\b([A-Z]{3})\b", text)
    if match:
        currency = match.group(1)
        text = text.replace(match.group(1), " ")
    for symbol, code in SYMBOL_TO_CURRENCY.items():
        if symbol in text:
            currency = currency or code
            text = text.replace(symbol, " ")
    text = text.strip().replace(" ", "").replace("'", "")
    if not re.fullmatch(r"-?[\d.,]+", text):
        raise ValueError(f"unparsable price: {raw!r}")
    if "," in text and "." in text:
        # The last separator is the decimal one.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        if len(tail) == 2 or (len(tail) != 3 and head):
            text = head.replace(",", "") + "." + tail
        else:
            text = text.replace(",", "")
    try:
        return Decimal(text), currency
    except InvalidOperation:
        raise ValueError(f"unparsable price: {raw!r}")


def format_price(amount, currency):
    """Format Decimal amount for a currency, e.g. EUR -> '49,90 €'."""
    symbol, position, dec_sep, thou_sep, decimals = CURRENCY_FORMATS.get(
        (currency or "USD").upper(), ("", "prefix", ".", ",", 2)
    )
    quantum = Decimal(1).scaleb(-decimals)
    value = amount.quantize(quantum, rounding=ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    digits = f"{abs(value):.{decimals}f}"
    whole, _, frac = digits.partition(".")
    groups = []
    while len(whole) > 3:
        groups.append(whole[-3:])
        whole = whole[:-3]
    groups.append(whole)
    number = thou_sep.join(reversed(groups))
    if decimals:
        number = number + dec_sep + frac
    if position == "prefix":
        return f"{sign}{symbol}{number}"
    return f"{sign}{number} {symbol}"


def discount_pct(price, sale_price):
    """Whole-percent discount, rounded half up; 0 when there is no sale."""
    if sale_price is None or price <= 0 or sale_price >= price:
        return 0
    pct = (price - sale_price) / price * 100
    return int(pct.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip().lower() for v in value]
    return [str(value).strip().lower()]


def sale_active(row, on):
    """True/False when sale dates exist, None when the row has none."""
    start = (row.get("sale_start") or "").strip() if isinstance(row.get("sale_start"), str) else row.get("sale_start")
    end = (row.get("sale_end") or "").strip() if isinstance(row.get("sale_end"), str) else row.get("sale_end")
    if not start and not end:
        return None
    if start and on < date.fromisoformat(str(start)):
        return False
    if end and on > date.fromisoformat(str(end)):
        return False
    return True


def condition_matches(when, ctx):
    """All present conditions must hold. Unknown keys are an error."""
    for key, expected in (when or {}).items():
        if key == "min_discount":
            if ctx["discount_pct"] < expected:
                return False
        elif key == "max_discount":
            if ctx["discount_pct"] > expected:
                return False
        elif key == "category_in":
            if ctx["category"] not in _as_list(expected):
                return False
        elif key == "brand_in":
            if ctx["brand"] not in _as_list(expected):
                return False
        elif key == "currency_in":
            if ctx["currency"].lower() not in _as_list(expected):
                return False
        elif key == "in_stock":
            if ctx["in_stock"] is not bool(expected):
                return False
        elif key == "on_sale":
            if ctx["on_sale"] is not bool(expected):
                return False
        elif key == "sale_active":
            if ctx["sale_active"] is not bool(expected):
                return False
        elif key == "price_gte":
            if ctx["effective_price"] < Decimal(str(expected)):
                return False
        elif key == "price_lte":
            if ctx["effective_price"] > Decimal(str(expected)):
                return False
        elif key == "title_contains":
            if str(expected).lower() not in ctx["title"].lower():
                return False
        else:
            raise ValueError(f"unknown rule condition: {key}")
    return True


def enrich_row(row, rules, on):
    """Return (enriched dict, list of issue strings) for one feed row."""
    issues = []
    product_id = str(row.get("id") or "").strip()
    title = str(row.get("title") or "").strip()
    if not product_id:
        issues.append("missing id")
    if not title:
        issues.append("missing title")
    if not str(row.get("image_url") or "").strip():
        issues.append("missing image_url")

    price = sale_price = None
    currency = str(row.get("currency") or "").strip().upper() or None
    try:
        price, found = parse_price(row.get("price"))
        currency = currency or found
    except ValueError as exc:
        issues.append(str(exc))
    if row.get("sale_price") not in (None, ""):
        try:
            sale_price, found = parse_price(row.get("sale_price"))
            currency = currency or found
        except ValueError as exc:
            issues.append(str(exc))
    currency = currency or "USD"
    if price is not None and price < 0:
        issues.append("negative price")
    if price is not None and sale_price is not None and sale_price > price:
        issues.append("sale_price above price")

    stock_raw = row.get("stock")
    in_stock = True
    if stock_raw not in (None, ""):
        try:
            in_stock = int(stock_raw) > 0
        except (TypeError, ValueError):
            in_stock = str(stock_raw).strip().lower() in ("in stock", "yes", "true")

    pct = discount_pct(price, sale_price) if price is not None else 0
    effective = sale_price if (sale_price is not None and price is not None and sale_price < price) else price
    ctx = {
        "discount_pct": pct,
        "category": str(row.get("category") or "").strip().lower(),
        "brand": str(row.get("brand") or "").strip().lower(),
        "currency": currency,
        "in_stock": in_stock,
        "on_sale": pct > 0,
        "sale_active": sale_active(row, on),
        "effective_price": effective if effective is not None else Decimal(0),
        "title": title,
    }

    badges = []
    for rule in rules.get("badges", []):
        if condition_matches(rule.get("when"), ctx):
            label = rule["badge"]
            if "{discount}" in label:
                if pct == 0:
                    continue
                label = label.replace("{discount}", str(pct))
            badges.append(label)

    template = rules.get("default_template", "default")
    for rule in rules.get("templates", []):
        if condition_matches(rule.get("when"), ctx):
            template = rule["template"]
            break

    enriched = dict(row)
    enriched.update(
        {
            "currency": currency,
            "discount_pct": pct,
            "badges": badges,
            "template": template,
            "display_price": format_price(effective, currency) if effective is not None else "",
            "display_original_price": (
                format_price(price, currency) if pct > 0 and price is not None else ""
            ),
            "in_stock": in_stock,
            "issues": issues,
        }
    )
    return enriched, issues


def enrich_feed(rows, rules, on):
    enriched_rows = []
    seen_ids = set()
    report = []
    for index, row in enumerate(rows, start=1):
        enriched, issues = enrich_row(row, rules, on)
        product_id = str(row.get("id") or "").strip()
        if product_id and product_id in seen_ids:
            issues.append("duplicate id")
            enriched["issues"] = issues
        if product_id:
            seen_ids.add(product_id)
        enriched_rows.append(enriched)
        for issue in issues:
            report.append({"row": index, "id": product_id or None, "issue": issue})
    return enriched_rows, report


def load_feed(path):
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    if path.lower().endswith(".json"):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("products", [])
        if not isinstance(data, list):
            raise ValueError("JSON feed must be a list of products")
        return data
    return list(csv.DictReader(io.StringIO(text)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("feed", help="product feed, .csv or .json")
    parser.add_argument("rules", help="rules JSON file")
    parser.add_argument("--date", help="evaluate sale windows on YYYY-MM-DD (default: today)")
    parser.add_argument("--format", choices=("json", "csv"), default="json")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any row has issues")
    args = parser.parse_args(argv)

    try:
        on = date.fromisoformat(args.date) if args.date else date.today()
        rows = load_feed(args.feed)
        with open(args.rules, encoding="utf-8") as handle:
            rules = json.load(handle)
        enriched, report = enrich_feed(rows, rules, on)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps({"products": enriched, "issues": report}, ensure_ascii=False, indent=2))
    else:
        fields = [
            "id", "title", "category", "brand", "currency", "display_price",
            "display_original_price", "discount_pct", "badges", "template",
            "in_stock", "image_url", "issues",
        ]
        writer = csv.DictWriter(sys.stdout, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in enriched:
            out = dict(row)
            out["badges"] = ";".join(row["badges"])
            out["issues"] = ";".join(row["issues"])
            writer.writerow(out)

    print(
        f"{len(enriched)} products, {sum(1 for r in enriched if r['badges'])} with badges, "
        f"{len(report)} issue(s)",
        file=sys.stderr,
    )
    return 1 if (args.strict and report) else 0


if __name__ == "__main__":
    raise SystemExit(main())
