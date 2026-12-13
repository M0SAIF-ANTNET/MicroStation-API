# Reference library: local files, approved paths, inert links

The learning catalog ships with the tool and is public. The reference library is
yours: a bounded set of notes the planner may use as context for a project.

## Three ways in

| Kind | How | What is stored |
|---|---|---|
| Upload | up to 20 files per import, 256 KB each, 2 MB per import | the decoded text (20k chars), SHA-256, size, name |
| Approved path | a file inside an approved intake root | the text and its provenance (`root:path`); the original is untouched |
| Link | an `https` URL with a public host | metadata only; it is **never fetched** |

Rejected: binary files (NUL bytes), non-text extensions, invalid base64, files
over the size cap, paths outside an approved root, links with credentials, IP
addresses, `localhost` and `.local`/`.internal` names.

## Content class and the online boundary

A reference is `company`, `public` or `synthetic`. Company references feed the
local planner's context and never enter an online payload: the payload's
conventions are filtered to public and synthetic entries. Links are excluded
from payloads entirely, because their content was never read.

## Per-project selection

The settings dialog lists references with checkboxes. A selected reference is
sent as `learning: ["ezdxf", "ref:ref-…"]` with the project run; the job records
it in `learning.json` with its provenance.

## Public page import (public demo only)

The one way to get a page's text is the existing approved fetch path: the URL
must be an entry in the curated learning catalog, `online.mode` must be
`public_demo`, the host must be allow-listed, and one exact request must be
approved by digest. The response is bounded, redirects are refused, and the text
is stripped of markup and stored as a public reference. In company mode the
control is not shown and the endpoint refuses.

There is no general "fetch this URL" endpoint, and adding one would defeat the
point of the catalog.
