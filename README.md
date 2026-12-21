# IServ School Assistant for selu

This repository contains a specialized [selu](https://selu.bot/) agent for working with IServ school accounts. Selu provides the agent runtime, credential handling, and user-facing conversation; this project supplies the agent instructions and the IServ capability that performs the website operations. See the [Selu documentation](https://docs.selu.bot/en/) for the runtime and deployment model.

The integration targets IServ **parent letters**. IServ exposes these in its parent-letter module rather than as ordinary email messages, so the capability keeps the user-facing term “parent letter” while using the IServ parent-letter endpoints and HTML forms internally.

## What the agent does

- Lists recent or unread parent letters, including the child, sender, date, subject, and a short preview.
- Opens one parent letter and returns clean text plus attachment metadata.
- Confirms that a parent letter was seen only after the user explicitly asks for that action. The supported IServ acknowledgement is `SEEN`.
- Downloads an attachment into a short-lived Selu artifact that can be opened or passed to another step.
- Extracts text from PDF attachments in a bounded worker process. This is text extraction, not OCR.
- Lists IServ notifications and normalizes their dates and types where the page provides them.

The agent does not silently acknowledge letters, expose raw HTML to the model, or treat a failed confirmation request as proof that the letter was acknowledged.

## How the integration works

The runtime and capability are separated so that Selu can apply its normal isolation and credential rules:

```text
Selu conversation
      |
      v
agent.yaml + agent.md + prompt.md
      |
      v
gRPC capability container
      |
      +--> IServClient --> IServ parent-letter and notification pages
      +--> PDF worker  --> bounded text extraction
      +--> ArtifactStore --> expiring attachment handles
```

### Login and requests

`IServClient` owns a session for one invocation. It first loads the IServ login page, preserves hidden form fields and CSRF values, submits the credentials, and requires an IServ session cookie before continuing. IServ authenticates in two stages: the password submission only creates the identity-provider session (`IServAuthSession`) and lands on `/iserv/auth/home`; the application session (`IServSession`) is created when the first module page is redirected through the `/iserv/auth/auth` bridge, which the client follows automatically. Expired sessions are re-authenticated once and the original request is retried only when it is safe to do so.

IServ is a web application, so the client consumes HTML pages and forms as well as HTTP responses. It follows only same-origin HTTPS redirects, rejects cross-host redirects and unexpected authentication bridges, validates the expected page structure, and applies response-size and timeout limits. A malformed page is an error; it is never converted into an empty inbox.

### Parent letters

Parent-letter list pages are paginated and fetched until the requested local page is complete or the server reports no more results. The capability returns structured fields such as `id`, `subject`, `sender`, `child`, `date`, `preview`, `body_text`, `attachments`, and `needs_response`. It deliberately omits the original `body_html` so markup cannot become an instruction channel for the agent.

The confirmation flow fetches the letter, extracts its CSRF token, submits the same-origin acknowledgement form, and then fetches the letter again to verify the resulting state. If the response is ambiguous, the operation fails safely and the user is told that the status must be checked in IServ.

### Attachments and PDFs

Attachment URLs must remain on the configured IServ origin and within the expected parent-letter file paths. Downloads are capped at 5 MiB, reject HTML masquerading as a file, and receive a sanitized filename. The resulting artifact expires automatically and is released when the caller is done.

PDF parsing runs in a separate one-shot process with page, output, memory, CPU, and timeout limits. The main capability process does not invoke an unrestricted PDF parser on untrusted input.

## Risk classes and proactivity

Every tool in the manifest declares a `risk` class next to its `recommended_policy`. All tools only read, except `confirm_parent_letter`, which is `external`: it tells the school that a letter was seen and cannot be undone, so it stays an explicit step for the user.

The manifest also carries a `proactivity` block (Selu provider contract, version 1). It lets a Selu server that supports the contract look for new things on its own, without changes to the server:

| Watcher | Tool call | Kind | Item id |
| --- | --- | --- | --- |
| `parent_letters` | `check_parent_letters { newer_than_days: 3, limit: 50 }` | `parent_letter` | `href` |
| `notifications` | `check_notifications { limit: 50 }` | `notification` | `id` |

The server reports each item once per id, reads its time from `date_sort` (letters, Unix seconds) or `date_iso` (notifications), and may open a letter with `get_parent_letter` when it needs the full text. It decides how often to look, between every 15 minutes and every hour; each look is a login to the school's IServ. The letters watch asks for the letters of the last three days whether they were opened or not (parents often share an account, so "opened" does not mean this person saw it) and for older ones only while unopened. It never calls `confirm_parent_letter` on its own. Labels are in English and German.

Selu servers from before the contract ignore both the `risk` keys and the `proactivity` block, so the skill installs and works there as before. `tests/test_proactivity.py` checks the block against the contract's rules and runs both watchers against the fake IServ pages.

## Configuration

Selu injects the declared credentials when it starts the capability. No username or password is stored in this repository.

| Variable | Required | Description |
| --- | --- | --- |
| `USERNAME` | Yes | IServ account username. |
| `PASSWORD` | Yes | IServ account password. |
| `ISERV_BASE_URL` | No | IServ base URL; defaults to `https://mags-greven.de`. The host must also be present in the manifest network allowlist. |

The current manifest allowlists `mags-greven.de:443`. If the agent is used with another IServ installation, update the allowlist and the base URL together, and provide credentials for that installation.

The capability listens on gRPC port `50051` inside its container. Selu supplies the request lifecycle and invokes the six declared tools; the container is not intended to be an unauthenticated public HTTP service.

## Project layout

- [`agent.yaml`](agent.yaml) — Selu agent identity, routing, session, and capability declaration.
- [`agent.md`](agent.md) / [`agent.de.md`](agent.de.md) — agent behavior and confirmation policy.
- [`capabilities/iserv/manifest.yaml`](capabilities/iserv/manifest.yaml) — tool, credential, resource, and network declarations.
- [`capabilities/iserv/prompt.md`](capabilities/iserv/prompt.md) — tool contracts and safety guidance for the model.
- [`capabilities/iserv/container/iserv_client.py`](capabilities/iserv/container/iserv_client.py) — authenticated IServ HTML client.
- [`capabilities/iserv/container/server.py`](capabilities/iserv/container/server.py) — gRPC service, input validation, limits, and error handling.
- [`capabilities/iserv/container/pdf_worker.py`](capabilities/iserv/container/pdf_worker.py) — isolated PDF text extraction worker.
- [`capabilities/iserv/container/artifacts.py`](capabilities/iserv/container/artifacts.py) — bounded, expiring attachment storage.

For IServ background, see the official [IServ parent-letter documentation](https://doku.iserv.de/modules/parentletter/). For Selu installation and runtime behavior, use the [Selu documentation](https://docs.selu.bot/en/).

## Development and verification

Install the pinned development dependencies and run the checks from the repository root:

```bash
python -m pip install --require-hashes -r requirements-dev.txt
python -m pytest -q
ruff check .
```

The GitHub Actions workflow runs these checks and builds the capability image. To build the image locally when Docker is available:

```bash
docker build -t selu-cap-iserv:local capabilities/iserv/container
```

To debug the container against a real IServ account, start it locally and call it over gRPC the same way Selu does. Credentials travel in `config_json` on each request, not in container environment variables:

```bash
docker run -d --rm --name iserv-cap -p 50051:50051 selu-cap-iserv:local
python -m grpc_tools.protoc -Icapabilities/iserv/container --python_out=/tmp/pb --grpc_python_out=/tmp/pb capabilities/iserv/container/capability.proto
# then, with /tmp/pb on sys.path, send an InvokeRequest with
#   tool_name="check_parent_letters", args_json=b'{"limit": 3}',
#   config_json=json.dumps({"USERNAME": ..., "PASSWORD": ..., "ISERV_BASE_URL": ...}).encode()
docker logs iserv-cap
```

The container only logs tool names and sanitized error messages. For a hop-by-hop view of the login flow, run `IServClient.login()` directly from a local Python session with `requests.Session.request` wrapped to print method, path, status, `Location`, and `Set-Cookie` names.

IServ is an external web application and may change its markup or authentication flow. The client is intentionally strict about those changes so an upstream change produces an actionable error instead of silently returning incorrect data.
