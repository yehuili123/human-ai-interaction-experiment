# Changelog

## V1.4
- Upgraded `/api/chat` to async DeepSeek API calls (`httpx.AsyncClient`) with dynamic, reply-length-based typing delay simulation for the human-coworker condition (`api_latency_ms`, `simulated_delay_ms`, `total_latency_ms` persisted per turn) and live typing-indicator bubbles on the frontend.
- Refined `system_prompt_human.txt` for `deepseek-flash` (`DeepSeek-V4.1-Flash`) to eliminate AI phrasing, robotic formatting, and question-mark drops while preserving ethics boundaries.
- Replaced HTTP Basic-only admin access with a dedicated `/admin/login` form, PBKDF2-SHA256 password verification, per-IP brute-force lockout, secure session cookies, and security audit logging (while retaining optional HTTP Basic compatibility).
- Added multi-criteria dashboard filtering (condition, status, UTC date range, ID/completion code) with matching filtered & full exports (Excel with `Sessions`, `Messages`, `Turns`, `Export_Info` sheets; UTF-8 BOM CSVs; structured JSON).
- Added Railway-friendly admin panels: masked API key status with one-click DeepSeek connectivity test, live hot-configurable partner profiles & typing-speed settings, and online SQLite snapshot backup (`/admin/backup.sqlite3`).
- Added `.env.example`, `.gitignore`, `pyproject.toml`, and expanded automated test coverage (`test_app.py`).

## V1.3
- Replaced the single generic partner identity with two randomized identity-framing conditions: AI Assistant and human coworker Alex.
- Both conditions use the same server-side DeepSeek engine; added matched condition-specific system prompts that preserve the assigned identity and respond contextually to the full conversation history.
- Added permuted-block randomization (four-person blocks, two AI and two coworker assignments per block) in live mode.
- Removed the participant-facing demo-mode badge.
- Added a post-experiment questionnaire link on the completion screen.
- Expanded the researcher dashboard with participant-level conversation review and Excel, CSV, and JSON exports.
- Added session metadata for prompt, consent, debriefing versions and ethics protocol reference.
- Added additive SQLite migrations so existing Railway Volume databases retain prior records.
- Added a live-mode startup gate for approved consent, ethics reference, external survey URL and configured debriefing.
- Separated default demo, pilot and live SQLite databases and scoped dashboard exports/session caps to the active mode to prevent test records from contaminating live-study exports.
- Added `PILOT_CONDITION=ai|human` so researchers can preview either identity framing with real DeepSeek responses before live recruitment; pilot records remain isolated from live-study records.
