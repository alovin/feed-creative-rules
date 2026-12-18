import json
import subprocess
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feed_creative_rules import (
    discount_pct,
    enrich_feed,
    format_price,
    parse_price,
)

RULES = {
    "default_template": "standard",
    "badges": [
        {"badge": "-{discount}%", "when": {"min_discount": 10, "sale_active": True}},
        {"badge": "SALE", "when": {"on_sale": True}},
        {"badge": "NEW", "when": {"title_contains": "2026"}},
        {"badge": "LAST ONES", "when": {"in_stock": False}},
    ],
    "templates": [
        {"template": "electronics-dark", "when": {"category_in": ["electronics"]}},
        {"template": "premium", "when": {"price_gte": 500}},
    ],
}
ON = date(2026, 12, 20)


def row(**kw):
    base = {
        "id": "SKU-1", "title": "Headphones", "price": "199.00",
        "sale_price": "129.00", "currency": "EUR", "category": "electronics",
        "brand": "Acme", "stock": "5", "image_url": "https://example.com/a.jpg",
        "sale_start": "2026-12-15", "sale_end": "2026-12-26",
    }
    base.update(kw)
    return base


class ParsePriceTests(unittest.TestCase):
    def test_plain_and_symbols(self):
        self.assertEqual(parse_price("49.90"), (Decimal("49.90"), None))
        self.assertEqual(parse_price("$1,299.00"), (Decimal("1299.00"), "USD"))
        self.assertEqual(parse_price("CHF 49.90"), (Decimal("49.90"), "CHF"))

    def test_decimal_comma(self):
        self.assertEqual(parse_price("49,90 €"), (Decimal("49.90"), "EUR"))
        self.assertEqual(parse_price("1.299,00 €"), (Decimal("1299.00"), "EUR"))

    def test_thousands_comma(self):
        self.assertEqual(parse_price("1,299"), (Decimal("1299"), None))

    def test_invalid(self):
        for bad in ("", None, "free", "12a34"):
            with self.assertRaises(ValueError):
                parse_price(bad)


class FormatPriceTests(unittest.TestCase):
    def test_markets(self):
        self.assertEqual(format_price(Decimal("49.9"), "EUR"), "49,90 €")
        self.assertEqual(format_price(Decimal("49.9"), "CHF"), "CHF 49.90")
        self.assertEqual(format_price(Decimal("1299"), "USD"), "$1,299.00")
        self.assertEqual(format_price(Decimal("1299.6"), "JPY"), "¥1,300")


class DiscountTests(unittest.TestCase):
    def test_rounding_and_no_sale(self):
        self.assertEqual(discount_pct(Decimal("199"), Decimal("129")), 35)
        self.assertEqual(discount_pct(Decimal("100"), Decimal("100")), 0)
        self.assertEqual(discount_pct(Decimal("100"), None), 0)
        self.assertEqual(discount_pct(Decimal("0"), Decimal("0")), 0)


class EnrichTests(unittest.TestCase):
    def test_full_row(self):
        enriched, report = enrich_feed([row()], RULES, ON)
        item = enriched[0]
        self.assertEqual(report, [])
        self.assertEqual(item["discount_pct"], 35)
        self.assertEqual(item["badges"], ["-35%", "SALE"])
        self.assertEqual(item["template"], "electronics-dark")
        self.assertEqual(item["display_price"], "129,00 €")
        self.assertEqual(item["display_original_price"], "199,00 €")

    def test_badge_disappears_after_sale_window(self):
        enriched, _ = enrich_feed([row()], RULES, date(2027, 1, 5))
        self.assertNotIn("-35%", enriched[0]["badges"])
        self.assertIn("SALE", enriched[0]["badges"])

    def test_template_fallback_and_premium(self):
        enriched, _ = enrich_feed(
            [row(category="shoes", sale_price="", price="80"),
             row(id="SKU-2", category="shoes", sale_price="", price="900")],
            RULES, ON,
        )
        self.assertEqual(enriched[0]["template"], "standard")
        self.assertEqual(enriched[1]["template"], "premium")

    def test_issues_reported_not_hidden(self):
        rows = [
            row(id="SKU-1", sale_price="299.00"),          # sale above price
            row(id="SKU-1"),                               # duplicate id
            row(id="", title="", image_url="", price="??"),  # broken row
        ]
        enriched, report = enrich_feed(rows, RULES, ON)
        issues = [r["issue"] for r in report]
        self.assertIn("sale_price above price", issues)
        self.assertIn("duplicate id", issues)
        self.assertIn("missing id", issues)
        self.assertIn("missing image_url", issues)
        self.assertTrue(any("unparsable" in i for i in issues))
        self.assertEqual(enriched[2]["display_price"], "")

    def test_out_of_stock_badge(self):
        enriched, _ = enrich_feed([row(stock="0")], RULES, ON)
        self.assertIn("LAST ONES", enriched[0]["badges"])
        self.assertFalse(enriched[0]["in_stock"])


class CliTests(unittest.TestCase):
    def test_examples_end_to_end(self):
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, str(root / "feed_creative_rules.py"),
             str(root / "examples" / "feed.csv"),
             str(root / "examples" / "rules.json"),
             "--date", "2026-12-20"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        by_id = {p["id"]: p for p in data["products"]}
        self.assertEqual(by_id["SKU-100"]["badges"], ["-35%", "SALE", "NEW"])
        self.assertEqual(by_id["SKU-200"]["display_price"], "CHF 49.90")
        self.assertEqual(data["issues"], [])


if __name__ == "__main__":
    unittest.main()
