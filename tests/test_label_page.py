"""The labeling page works in a real browser: render, keyboard labels, persistence, filters, export."""
import json
from pathlib import Path
import pytest

PAGE = Path(__file__).resolve().parent.parent / "labels/label.html"


@pytest.mark.skipif(not PAGE.exists(), reason="run scripts/build_label_page.py first")
@pytest.mark.skipif(not PAGE.exists(), reason="labels/label.html is generated locally from private data")
def test_label_page(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(accept_downloads=True); page = ctx.new_page()
        errors = []; page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(PAGE.as_uri())
        total = page.evaluate("D.items.length")
        assert total > 100 and "0 / %d reviewed" % total in page.inner_text("#stats")
        first = page.inner_text(".row.cur .t")
        page.keyboard.press("y")                       # label current item yes; todo filter moves on
        assert page.inner_text(".row.cur .t") != first or total == 1
        page.keyboard.press("n"); page.keyboard.press("Enter")   # no, then accept pre-label
        assert "3 / %d reviewed" % total in page.inner_text("#stats")
        page.reload()                                 # persisted in localStorage
        assert "3 / %d reviewed" % total in page.inner_text("#stats")
        page.click('[data-f="all"]'); page.keyboard.press("j"); page.keyboard.press("k")
        page.click('[data-f="S0 forced"]')
        assert page.locator(".row").count() == page.evaluate("D.items.filter(i => i.s0 === 'signoff').length")
        with page.expect_download() as dl:
            page.click("#bx")
        out = json.loads(Path(dl.value.path()).read_text())
        assert len(out) == 3 and {o["source"] for o in out} >= {"human"}
        assert out[0]["needs_signoff"] is True and out[1]["needs_signoff"] is False
        assert not errors, errors
        b.close()
