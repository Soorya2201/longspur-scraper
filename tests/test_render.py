"""README tables: no cell may hold a word GitHub can't wrap (it widens that day's whole table)."""
import html
import re
from pathlib import Path

from longspur import render as R

BASE64 = ("“[data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAABaAAAAEsCAYAAAA1nRR4AAAQAElEQVR4AezdW3bTSvb48V2mT"
          "+JzzkP7vJFw1mozgoYRdDKChhGQjIBkBIQREEZAGAH0C")


def _longest_word(cell_html: str) -> int:
    text = html.unescape(re.sub(r"<[^>]+>", " ", cell_html))
    return max((len(w) for w in text.split()), default=0)


def test_quote_drops_pasted_images_and_cuts_long_words():
    q = R._quote("Must be a US citizen " + BASE64)
    assert "base64" not in q and "[image]" in q
    assert R._quote("see https://example.com/" + "a" * 80).endswith("…")
    assert _longest_word(R._quote("x" * 300)) <= 35
    assert R._quote("a < b & “c”") == "a &lt; b &amp; “c”"
    assert len(R._quote("word " * 100)) <= 140


def test_row_with_a_pasted_image_stays_narrow():
    j = {"title": "Intern, Machine Learning Engineer", "company": "Persona AI Inc", "score": 72, "bucket": "intern",
         "first_seen": 0, "locations": ["Houston, TX"], "loc_tier": "tx", "url": "https://example.com",
         "auth": ["mention", "mentions sponsorship / citizenship", BASE64],
         "warnings": ["https://example.com/" + "z" * 120]}
    row = R._row(j, {})
    assert "base64" not in row
    assert _longest_word(row) <= 35


def test_published_readme_has_no_unwrappable_words():
    readme = Path(__file__).resolve().parent.parent / "README.md"
    if not readme.exists():
        return
    bad = [(i, w[:60]) for i, line in enumerate(readme.read_text().splitlines(), 1) if line.startswith("<tr><td>")
           for w in html.unescape(re.sub(r"<[^>]+>", " ", line)).split() if len(w) > 35]
    assert not bad, f"README rows with words GitHub can't wrap (regenerate the README): {bad[:5]}"
