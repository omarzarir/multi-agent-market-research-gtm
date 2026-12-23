# gtm-report (Phase 9a)

Exports a run report (n8n gate output or CrewAI `output/runs/*.json`) to PDF, Word and Markdown.
No Google account needed. Google Docs upload is Phase 9b.

```bash
uv sync
uv run gtm-report ../crewai-impl/output/runs/<run>.json     # writes ../output/generated-reports/
uv run pytest -q
```

Rules it follows: nothing is invented (every sentence is from the report); each claim shows its
`[EV-...]` ids and uncited claims are marked `[UNCITED]`; MOCK runs get a banner; the appendix lists
the real sources and the quality numbers of that single run. Web text is escaped before rendering.
Generated files go to `output/generated-reports/`, which is git-ignored.

## Phase 9b: upload to Google Docs

```bash
uv run gtm-gdocs login                  # one-time sign-in (you do it in the browser)
uv run gtm-gdocs upload ../crewai-impl/output/runs/<run>.json --pdf
```

One-time Google Cloud setup (all in the browser, with your own Google account):
1. Create a project, then enable the **Google Drive API**.
2. Google Auth Platform: **Branding** (app name, your email), **Audience** (External, add yourself
   as a **test user**), **Clients** > Create client > **Desktop app** > download the JSON.
3. Move the JSON to `~/.config/gtm-gdocs/client_secret.json` (never into the repo).

Safety: scope is `drive.file` (only files this tool creates); the Doc is private (nothing is
shared); the client file and the token live outside the repo with mode 600; MOCK runs get a
`[MOCK]` title. In "Testing" mode Google expires the token after 7 days: run `login` again.
