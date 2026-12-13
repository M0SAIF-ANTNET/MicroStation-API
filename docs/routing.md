# Routing: local first, and honest about why it stopped

The orchestrator tries each section with the rule-based parser, then the local
model. When neither draws it, `cadai/routing` decides whether a provider could
even help. The decision is a pure function of the section's failure code, the
content class, the mode, and the provider state; no model is involved.

## Failure codes

| Code | Meaning | Action |
|---|---|---|
| `local_ok` | drawn locally | none |
| `engine_unsupported` | the backend cannot draw a needed primitive (V8i and arcs) | stop |
| `local_planning_failure` | the planner produced no valid drawing from text that has dimensions | `offer_online` if public and configured |
| `local_unavailable` | the local model did not answer (connection/timeout) | `retry_local`, never online |
| `local_refused` | the local server refused the request (usually HTTP 4xx) | `offer_online` if public |
| `missing_input` | the section states a shape but no dimension at all | `needs_input` |
| `not_configured` | no planner was chosen | `retry_local` |
| `content_private` | a company or unlabelled source | stop |

## The four rules that matter

1. **An engine limit is not a planning limit.** V8i cannot draw arcs in this
   build. No provider changes that, so an arc section is never offered online.
2. **A connection failure never becomes a cloud call.** If the local model is
   not running, the answer is "start it and retry".
3. **A missing dimension is never filled in.** Not locally, not by a provider.
4. **Company content is refused before a payload exists**, whatever else is
   configured.

`offer_online` only enables the review step. There is no code path where a
routing decision sends anything.

## Where it is recorded

Each run writes `routing.json` and puts the decision on every section in
`project.json` and `status.json`. The API recomputes the decision when the page
reads a job, because a provider may have been configured after the run.
