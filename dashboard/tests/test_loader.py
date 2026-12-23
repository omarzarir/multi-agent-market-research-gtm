from pathlib import Path

from gtm_dashboard.loader import escape_md, evidence_rows, kpi_rows, load_runs, runs_table, safe_url

FX = Path(__file__).parent / "fixtures"


def test_loads_valid_runs_and_skips_bad_files():
    res = load_runs([FX])
    assert len(res.runs) == 3
    assert {f for f, _ in res.skipped} == {"broken.json", "incomplete.json"}


def test_missing_dir_is_ignored():
    assert load_runs([FX / "nope"]).runs == []


def test_mock_detection_and_implementation():
    runs = {r.run_id: r for r in load_runs([FX]).runs}
    mock = next(r for r in runs.values() if r.is_mock)
    assert mock.implementation == "CrewAI"
    assert not runs["run-fixture-n8n"].is_mock and runs["run-fixture-n8n"].implementation == "n8n"


def test_kpis_only_judge_what_a_run_can_show():
    run = load_runs([FX]).runs[0]
    rows = {r["KPI"]: r for r in kpi_rows(run)}
    assert rows["Human rubric"]["Result"] == "not measured"
    assert rows["Reproducibility"]["Result"] == "not measured"
    assert rows["Citation rate (claims with evidence)"]["Result"] in ("meets", "below target")


def test_kpi_below_target_is_reported():
    run = load_runs([FX]).runs[0]
    run.data["validation"]["stats"]["strong_source_share"] = 0.0
    row = next(r for r in kpi_rows(run) if r["KPI"].startswith("Primary"))
    assert row["Result"] == "below target"


def test_runs_table_labels_mock():
    t = {r["run_id"]: r for r in runs_table(load_runs([FX]).runs)}
    assert t["run-fixture-crew"]["data"] == "real tools"
    assert any(r["data"] == "MOCK" for r in t.values())


def test_untrusted_text_is_neutralised():
    assert "<" not in escape_md("<script>x</script>").replace("\\<", "")
    assert safe_url("javascript:alert(1)") == "" and safe_url("https://a.com/x") == "https://a.com/x"


def test_evidence_rows_drop_bad_urls():
    run = load_runs([FX]).runs[0]
    run.data["evidence"][0]["source_url"] = "javascript:alert(1)"
    assert evidence_rows(run)[0]["url"] == ""


def test_old_report_without_evidence_source_is_still_flagged_mock():
    run = load_runs([FX]).runs[0]
    run.data.pop("evidence_source", None)
    run.data["warnings"] = ["Evidence is MOCK data from stub tools."]
    assert run.is_mock
    run.data["warnings"] = ["SAMPLE BRIEF"]
    run.data["evidence"] = []
    assert not run.is_mock


def test_old_report_is_flagged_mock_from_its_evidence_urls():
    run = load_runs([FX]).runs[0]
    run.data.pop("evidence_source", None)
    run.data["warnings"] = ["SAMPLE BRIEF"]
    run.data["evidence"] = [{"evidence_id": "EV-1", "title": "MOCK page 1",
                             "source_url": "https://mock.example/finding-1"}]
    assert run.is_mock
    run.data["evidence"] = [{"evidence_id": "EV-1", "title": "Vyapar Plans and Pricing",
                             "source_url": "https://vyaparapp.in/pricing"}]
    assert not run.is_mock
