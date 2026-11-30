# `/v1/chat/completions` Removal Plan

goose-proxy exposes `POST /v1/chat/completions` as a deprecated compatibility
route. This document records what the route does, who it is for, and how it will be
removed in a future major version so the compatibility layer is not carried
indefinitely.

## The `/v1/chat/completions` alias

`/v1/chat/completions` is an alias of `/v1/responses`. Both routes share the same
code in `src/goose_proxy/v1.py`: the request body is forwarded **unchanged** to
`{backend.endpoint}/responses`, with the `model` field cleared, and the backend
reply (JSON or SSE) is returned **unchanged**.

There is **no translation** between the Chat Completions and Responses API formats.
The route only accepts the old URL.

Version 1.0.0 behaved differently: it exposed only `/v1/chat/completions` and
translated every request and reply between the two formats (see
[api-translation.md](api-translation.md)). Later versions removed that translation
and moved to a verbatim Responses API passthrough.

## Known Limitations

Some LCORE versions (for example `0.6.8`) accepts only Responses API bodies. Its
`ResponsesRequest` model requires `input` and rejects unknown fields
(`extra: forbid`), so a body with `messages` fails validation (HTTP 422).

goose chooses the request format from the provider's `base_path`. A path containing
`chat/completions` makes goose send a Chat Completions body
(`goose/crates/goose-providers/src/openai.rs`, `should_use_responses_api`). A path
ending in `responses` makes it send a Responses body.

| Client sends | Calls | Result with the alias |
|---|---|---|
| Responses body | `/v1/chat/completions` | Works, because the body is already valid for the backend. |
| Chat Completions body (`messages`) | `/v1/chat/completions` | Reaches the backend untranslated and is rejected by it. |
| Responses body | `/v1/responses` | Works. This is the supported path. |

The alias therefore protects only a client that sends Responses bodies to the old
URL. The test `test_chat_format_body_is_forwarded_unchanged` in `tests/test_v1.py`
pins this behavior.

## Migration path to `/v1/responses`

For each consumer, set the provider base path to `v1/responses`:

1. In `~/.config/goose/custom_providers/rhel_cla.json`, set `"base_path": "v1/responses"`.
2. In `~/.config/goose/config.yaml`, set `OPENAI_BASE_PATH: v1/responses`.
3. Restart goose.

### What `goose-init.sh` does automatically

The RPM installs `goose-init.sh` into `/etc/profile.d/`, so it runs for shells that
read that directory. Each run:

1. Creates `~/.config/goose/custom_providers/rhel_cla.json` from the packaged copy
   **only if it does not exist**.
2. Creates `~/.config/goose/config.yaml` from the packaged copy **only if it does not
   exist**.
3. If `config.yaml` already exists, checks these three lines for an exact match:

   | Key | Expected value |
   |---|---|
   | `GOOSE_PROVIDER` | `rhel_cla` |
   | `OPENAI_BASE_PATH` | `v1/responses` |
   | `OPENAI_HOST` | `http://127.0.0.1:7080` |

   If any of the three is missing or different, it rewrites **all three** to the
   expected values (appending any that are absent) and prints
   `[goose-init] Config updated: migrated provider/endpoint keys to current values.`
   to stderr. Every other line in `config.yaml` (extensions, model settings, custom
   keys) is left as it was.

### What it does not do

- It never modifies an existing `custom_providers/rhel_cla.json`. An install from
  goose-proxy 1.0.0 keeps `base_path: v1/chat/completions` there, so step 1 above
  must be done by hand. goose reads `base_path` for a custom provider from this file
  (`from_declarative_config` in `goose/crates/goose-providers/src/openai.rs`), not from
  `OPENAI_BASE_PATH` in `config.yaml`. This comes from reading the code and has not
  been run against a real stale install.
- It overwrites a customised `OPENAI_HOST` (for example a different port) with
  `http://127.0.0.1:7080` when it migrates.
- It does not restart goose, so step 3 is always manual.

`tests/test_goose_init.py` covers file creation, updating a stale `OPENAI_BASE_PATH`,
appending a missing key, and preserving custom settings. It does not cover the
`OPENAI_HOST` overwrite or an existing provider file being left stale.

## Proposed Deprecation timeline

Version numbers below are placeholders for the team to replace.

| Stage | Release | Behavior |
|---|---|---|
| Deprecated | the release that adds the alias | Route works as an alias. Docs and the route docstring mark it deprecated. |
| Removed | next major release, (v2.0.0 or v1.2.0) | The route is deleted. Requests to it return 404. |

Removal should wait until the warnings show no remaining use, or until the support
window of the 1.x line ends **(proposal)**.


## Removal checklist

When removal is prepared:

1. Delete the `chat_completions` route from `src/goose_proxy/v1.py`.
2. Delete `TestChatCompletions` from `tests/test_v1.py`.
3. Remove the route from the endpoints table in `api-translation.md` and from the man
   page in `docs/man/goose-proxy.rst`.
4. Confirm `goose-init.sh` no longer needs to handle `v1/chat/completions` values.
5. Add a release note stating the route is removed and showing the migration steps.
