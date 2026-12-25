# Repository Guidelines

## Project Structure

- Start with `md/PROJECT.md` for deliverables, scoring, and the evaluator API contract.
- Read `1797841775583-dellivery_pack_v1.1/` for the client brief, kickoff transcript, and sample data. Use `ndr_events.jsonl` as shipment fixtures and `sample_conversations.jsonl` as dialogue fixtures with expected outcomes. Keep the original fixtures intact.
- Put the required discovery note in `docs/discovery.md` and keep it to two pages. Cover users, the current process, success metrics, scope, and risks.
- As the app takes shape, keep customer chat, the ops console, conversation rules, background jobs, and the transport management system (TMS) client separate. Share the same conversation logic between the chat and evaluator routes.

## Development and Style

The workspace currently contains the brief and pilot pack. There are no application files, build commands, or test runner yet. When scaffolding the app, document the actual install, run, build, lint, and test commands in the root README.

For TypeScript, use two-space indentation, `camelCase` for variables and functions, and `PascalCase` for components and types. Keep shipment actions explicit and validate customer confirmation before sending a write. Preserve the evaluator routes and payloads exactly as specified in the brief, and gate them with an environment flag.

## Verification

Check English, Hindi, Hinglish, and Tamil flows against the sample conversations. Cover invalid pincodes, refusal, abuse, `STOP`, human takeover, and one reminder before handing an unanswered conversation to ops. Exercise TMS pagination and the per-key rate limit. Simulate a successful reschedule whose response is lost. Verify that the retry reuses the same idempotency key and creates one booking.

## Secrets and Customer Data

Keep API keys in environment variables. Mask customer phone numbers and addresses before sending content to the model or writing logs. Use redacted examples in screenshots and pull requests.

## Commits and Pull Requests

Git history is unavailable in this workspace. Use short, action-oriented commit subjects such as “Retry confirmed TMS writes safely.” In pull requests, describe the behavior change and how it was verified. Link an issue when available and include redacted screenshots for visible changes.
