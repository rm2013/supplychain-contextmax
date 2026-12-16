# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 2.x | Yes |
| 1.x and older | No |

## Reporting a vulnerability

Please report suspected vulnerabilities privately, using the repository's
private security advisory form if it is hosted on GitHub. Do not open a public
issue, and do not include live API keys or customer data in a report.

A useful report includes:

- affected version or commit,
- a minimal reproduction or proof of concept,
- the impact you believe it has,
- any suggested fix or mitigation.

This is a small project without a guaranteed response SLA; reports are
acknowledged and addressed on a best-effort basis. Please give maintainers a
reasonable chance to fix the issue before public disclosure.

## Security model and deployment guidance

The console is a demonstration/HITL prototype, not a hardened multi-tenant
service. Read this before exposing it beyond localhost.

- **Authentication:** the console is local-first. When `CONSOLE_API_TOKEN` is
  set, API clients must present the token; when it is unset, only loopback
  clients may call the API (non-local access is rejected unless
  `CONSOLE_ALLOW_INSECURE_REMOTE=1` is explicitly set). The token is a shared
  secret, not a per-user identity. Put TLS and real user authentication in a
  reverse proxy in front of the app.
  **Behind a reverse proxy, always set `CONSOLE_API_TOKEN`:** a proxy on
  localhost makes remote requests appear to come from loopback, and forwarding
  headers are not trusted as identity. Cookie-authenticated state changes also
  require a same-origin `Origin` header.
- **Action approval:** the agent can only *draft* write-shaped actions. A human
  must approve or reject them, and approval only records a decision (there is
  no ERP write in this repository). The approver identity supplied by the
  client is not cryptographically verified unless an authenticating proxy
  provides it.
- **Untrusted inputs:** dataset records, supplier emails, OCR extracts, log
  free text, tool output, and model output are all untrusted. Prompt-injection
  detection in `src/guards.py` is heuristic (pattern based); it is a
  defense-in-depth signal, not a guarantee. Treat any model conclusion as a
  draft for human review.
- **Secrets:** keep `SUBQ_API_KEY` in `.env` or the process environment. Never
  bake it into an image or commit it. `.env` is gitignored and excluded from the
  Docker build.
- **Rate limiting:** request rate limits are configurable; enable them for any
  shared deployment (see `docs/operations.md`).
- **Data:** the bundled dataset is synthetic. The JSON stores contain prompts,
  model output, and operator decisions; treat `data/` as sensitive if real
  operational data is ever loaded, and restrict filesystem access accordingly.
- **Dependencies:** keep `requirements.txt` and the base image patched. Upper
  bounds are set to avoid surprise major-version changes.

## Known limitations

- Background jobs run in-process; the documented deployment is single-process.
- Persistence is JSON-file based, with no encryption at rest.
- The model can be wrong or manipulated; the HITL gate is a safety net, not a
  proof of correctness.
