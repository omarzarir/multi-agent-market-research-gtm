"""Open every page with Streamlit's AppTest and fail on any exception."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import gtm_dashboard.app as app_mod

FX = Path(__file__).parent / "fixtures"
APP = str(Path(app_mod.__file__))


@pytest.mark.parametrize("page", ["Overview", "Evidence", "Analysis", "Strategy",
                                  "Run details", "n8n vs CrewAI"])
def test_every_page_renders(monkeypatch, page):
    monkeypatch.setenv("GTM_RUN_DIRS", str(FX))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]


def test_empty_state(monkeypatch, tmp_path):
    monkeypatch.setenv("GTM_RUN_DIRS", str(tmp_path))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "No run reports found"


@pytest.mark.parametrize("page", ["Analysis", "Strategy"])
def test_n8n_native_run_renders_on_analysis_and_strategy(monkeypatch, page):
    monkeypatch.setenv("GTM_RUN_DIRS", str(FX))
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.selectbox[0].select(
        next(o for o in at.sidebar.selectbox[0].options if "n8nx" in o)).run()
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
