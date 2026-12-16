# Changelog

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
