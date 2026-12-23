"""Upload a run report to Google Drive as a Google Doc (and optionally the PDF).

    gtm-gdocs login                       # one-time browser sign-in, you do this yourself
    gtm-gdocs upload <run.json> [--pdf]

Security choices
- Scope is ``drive.file``: the tool can only see files that IT created, not the rest of your Drive.
- The OAuth client file and the token live in ~/.config/gtm-gdocs/ (mode 600), never in the repo.
- Nothing is ever shared: no permission is added, so the Doc is private to your own account.
- No password is typed anywhere by this tool; the sign-in happens on Google's own page.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from .cli import export
from .model import is_mock, load_report

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
CONFIG_DIR = Path(os.environ.get("GTM_GDOCS_DIR", Path.home() / ".config" / "gtm-gdocs"))
CLIENT_FILE = "client_secret.json"
TOKEN_FILE = "token.json"
DOC_MIME = "application/vnd.google-apps.document"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class SetupError(RuntimeError):
    """A problem the user can fix; the message says how."""


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def client_path(cfg: Path = CONFIG_DIR) -> Path:
    p = cfg / CLIENT_FILE
    if not p.exists():
        raise SetupError(f"{p} not found. Download the OAuth client JSON from Google Cloud, then "
                         f"move it there (see the README, Phase 9b).")
    return p


def login(cfg: Path = CONFIG_DIR, port: int = 8085) -> Path:
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(client_path(cfg)), SCOPES)
    print("Open the link below in Windows Chrome, sign in yourself, and click Allow.\n"
          f"Google will then send you back to http://localhost:{port}/ ...")
    creds = flow.run_local_server(port=port, open_browser=False, prompt="consent",
                                  authorization_prompt_message="\n{url}\n",
                                  success_message="Signed in. You can close this tab.")
    token = cfg / TOKEN_FILE
    _write_private(token, creds.to_json())
    return token


def credentials(cfg: Path = CONFIG_DIR):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    token = cfg / TOKEN_FILE
    if not token.exists():
        raise SetupError("Not signed in yet. Run: uv run gtm-gdocs login")
    creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _write_private(token, creds.to_json())
        else:
            raise SetupError("Sign-in expired. Run: uv run gtm-gdocs login")
    return creds


def drive_service(cfg: Path = CONFIG_DIR):
    from googleapiclient.discovery import build
    return build("drive", "v3", credentials=credentials(cfg), cache_discovery=False)


def upload_report(service, report: Path, with_pdf: bool = False) -> dict[str, str]:
    """Create a Google Doc (converted from the .docx) and optionally the PDF. Returns name -> link."""
    from googleapiclient.http import MediaFileUpload
    d = load_report(report)
    brief = d.get("brief") or {}
    base = f"GTM plan - {brief.get('company_name', 'Untitled')} - {d['run_id']}"
    if is_mock(d):
        base = "[MOCK] " + base
    links: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        files = export(report, ["docx"] + (["pdf"] if with_pdf else []), Path(tmp))
        docx = next(f for f in files if f.suffix == ".docx")
        doc = service.files().create(
            body={"name": base, "mimeType": DOC_MIME},
            media_body=MediaFileUpload(str(docx), mimetype=DOCX_MIME, resumable=False),
            fields="id,name,webViewLink").execute()
        links[doc["name"]] = doc["webViewLink"]
        if with_pdf:
            pdf = next(f for f in files if f.suffix == ".pdf")
            up = service.files().create(
                body={"name": base + ".pdf"},
                media_body=MediaFileUpload(str(pdf), mimetype="application/pdf", resumable=False),
                fields="id,name,webViewLink").execute()
            links[up["name"]] = up["webViewLink"]
    return links


def main() -> None:
    ap = argparse.ArgumentParser(prog="gtm-gdocs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="one-time Google sign-in")
    up = sub.add_parser("upload", help="upload a run report as a Google Doc")
    up.add_argument("report", type=Path)
    up.add_argument("--pdf", action="store_true", help="also upload the PDF")
    a = ap.parse_args()
    try:
        if a.cmd == "login":
            print(f"Signed in. Token saved to {login()} (readable only by you).")
        else:
            for name, link in upload_report(drive_service(), a.report, a.pdf).items():
                print(f"created: {name}\n  {link}")
    except SetupError as exc:
        print(f"setup needed: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
