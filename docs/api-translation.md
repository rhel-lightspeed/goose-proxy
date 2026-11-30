# API Translation (Deprecated)

> **Deprecated.** goose-proxy no longer translates between API formats. This page is
> kept only to record that earlier versions did.

## History

Version 1.0.0 exposed only `POST /v1/chat/completions`. It translated each request
from the Chat Completions format to the Responses API (`messages` to `input`, tools
flattened, system messages dropped) and translated the backend reply, including SSE
streams, back. That code lived in `src/goose_proxy/translators/` and
`src/goose_proxy/models/`, and can be read at the `1.0.0` git tag.

Later versions removed the translation. The proxy now forwards Responses API bodies
unchanged.

## Current behavior

- The request body is forwarded as-is to `{backend.endpoint}/responses`, with `model`
  set to `""` so the backend picks the model.
- The backend reply (JSON or SSE) is returned as-is.
- The proxy adds the headers `X-LCS-Merge-Server-Tools: true` and
  `X-LCS-Shield-After-Last-Refusal: true`.
- Backend errors and connection failures are returned in OpenAI error format. A
  failure partway through a stream emits an SSE `error` event.

## Endpoints

| Proxy Endpoint         | Backend Endpoint | Method | Notes |
|------------------------|------------------|--------|-------|
| `/v1/responses`        | `/responses`     | POST   | Primary endpoint. |
| `/v1/chat/completions` | `/responses`     | POST   | Deprecated alias, no translation. See [chat-completions-removal.md](chat-completions-removal.md). |
| `/v1/models`           | *(none)*         | GET    | Fixed list with `RHEL-command-line-assistant`. |
