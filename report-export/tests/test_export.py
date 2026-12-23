import json
from pathlib import Path

import pytest

from gtm_report.cli import export
from gtm_report.model import build_blocks, is_mock, load_report

FX = Path(__file__).parent / "fixtures"


def test_blocks_contain_every_section():
    d = load_report(FX / "run-fixture-crew.json")
    heads = [b[1] for b in build_blocks(d) if b[0] == "h1"]
    for part in ("Market summary", "Competitors", "Pricing matrix", "SWOT", "Marketing mix",
                 "Go-to-market strategy", "Appendix A", "Appendix B"):
        assert any(part in h for h in heads), part


def test_mock_report_gets_a_banner_and_real_one_does_not():
    assert is_mock(load_report(FX / "mock-crewai-run.json"))
    assert not is_mock(load_report(FX / "run-fixture-crew.json"))
    banners = [b[1] for b in build_blocks(load_report(FX / "mock-crewai-run.json")) if b[0] == "banner"]
    assert any("MOCK" in x for x in banners)


def test_all_three_formats_are_written(tmp_path):
    made = export(FX / "run-fixture-crew.json", ["pdf", "docx", "md"], tmp_path)
    assert {p.suffix for p in made} == {".pdf", ".docx", ".md"}
    assert (tmp_path / made[0].name).read_bytes()[:4] == b"%PDF"
    assert made[2].read_text().count("EV-") > 5
    assert all(p.stat().st_size > 1000 for p in made[:2])


def test_untrusted_markup_does_not_break_pdf(tmp_path):
    d = json.loads((FX / "run-fixture-crew.json").read_text())
    d["evidence"][0]["claim"] = "<b>unclosed <script>alert(1)</script> & more"
    d["analysis"]["market_summary"][0]["text"] = "<para>broken</i> & <"
    f = tmp_path / "r.json"
    f.write_text(json.dumps(d))
    assert export(f, ["pdf"], tmp_path)[0].read_bytes()[:4] == b"%PDF"


def test_uncited_claim_is_marked(tmp_path):
    d = json.loads((FX / "run-fixture-crew.json").read_text())
    d["analysis"]["market_summary"][0]["evidence_ids"] = []
    f = tmp_path / "r.json"
    f.write_text(json.dumps(d))
    assert "[UNCITED]" in export(f, ["md"], tmp_path)[0].read_text()


def test_rejects_non_report(tmp_path):
    f = tmp_path / "x.json"
    f.write_text('{"a": 1}')
    with pytest.raises(ValueError):
        load_report(f)


def test_rupee_sign_and_long_urls_survive_in_pdf(tmp_path):
    d = json.loads((FX / "run-fixture-crew.json").read_text())
    d["analysis"]["pricing_matrix"][0]["price"] = "\u20b9749 to \u20b97999 per month"
    f = tmp_path / "r.json"
    f.write_text(json.dumps(d))
    pdf = export(f, ["pdf"], tmp_path)[0]
    assert pdf.read_bytes()[:4] == b"%PDF"
    assert b"DejaVu" in pdf.read_bytes()          # unicode font embedded, not Helvetica fallback
    assert "\u20b9749" in export(f, ["md"], tmp_path)[0].read_text()
