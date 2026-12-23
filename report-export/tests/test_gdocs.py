"""Google Drive is mocked: no network, no account, no secrets."""
import json
import stat
from pathlib import Path

import pytest

from gtm_report import gdocs

FX = Path(__file__).parent / "fixtures"


class FakeFiles:
    def __init__(self):
        self.calls = []

    def create(self, body, media_body=None, fields=None):
        self.calls.append((body, media_body.mimetype() if media_body else None, fields))
        outer = self

        class Req:
            def execute(self_inner):
                n = len(outer.calls)
                return {"id": f"id{n}", "name": body["name"], "webViewLink": f"https://docs.google.com/x/{n}"}
        return Req()


class FakeService:
    def __init__(self):
        self._files = FakeFiles()

    def files(self):
        return self._files

    def permissions(self):                       # sharing must never be used
        raise AssertionError("upload must not change sharing")


def test_scope_is_the_narrowest_possible():
    assert gdocs.SCOPES == ["https://www.googleapis.com/auth/drive.file"]


def test_upload_converts_docx_to_a_google_doc_and_never_shares():
    svc = FakeService()
    links = gdocs.upload_report(svc, FX / "run-fixture-crew.json")
    (body, mime, fields), = svc.files().calls
    assert body["mimeType"] == gdocs.DOC_MIME and mime == gdocs.DOCX_MIME
    assert body["name"].startswith("GTM plan - ") and not body["name"].startswith("[MOCK]")
    assert list(links.values())[0].startswith("https://docs.google.com/")


def test_pdf_is_uploaded_only_when_asked():
    svc = FakeService()
    gdocs.upload_report(svc, FX / "run-fixture-crew.json", with_pdf=True)
    kinds = [c[1] for c in svc.files().calls]
    assert kinds == [gdocs.DOCX_MIME, "application/pdf"]


def test_mock_reports_are_labelled_in_the_title():
    svc = FakeService()
    gdocs.upload_report(svc, FX / "mock-crewai-run.json")
    assert svc.files().calls[0][0]["name"].startswith("[MOCK] ")


def test_missing_client_file_gives_a_clear_message(tmp_path):
    with pytest.raises(gdocs.SetupError, match="client_secret.json"):
        gdocs.client_path(tmp_path)


def test_not_signed_in_gives_a_clear_message(tmp_path):
    with pytest.raises(gdocs.SetupError, match="login"):
        gdocs.credentials(tmp_path)


def test_token_file_is_private(tmp_path):
    target = tmp_path / "cfg" / "token.json"
    gdocs._write_private(target, json.dumps({"x": 1}))
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700


def test_secrets_never_live_inside_the_project():
    assert Path.home() in gdocs.CONFIG_DIR.parents or gdocs.CONFIG_DIR.is_absolute()
    assert "report-export" not in str(gdocs.CONFIG_DIR)
