# Pauhu Edge AI

A command line client (`pauhu-edge`) that lists the Pauhu demo backend's tools, checks your device offline and asks the backend a question.

## Install and use

Needs Python 3.9+ and nothing else (standard library only). This installs a small command line client, `pauhu-edge`. The on-device reading, speech and vision modules described further down are proposed and not built.

```sh
pip install .
read -rs PAUHU_DEV_KEY && export PAUHU_DEV_KEY   # paste your Pauhu developer key, never commit it
pauhu-edge device                    # offline: OS, CPU count, memory, Python version
pauhu-edge tools                     # lists the backend tools
pauhu-edge ask "How can a device transcribe spoken Finnish?"
```

- `device` runs locally, makes no network request and prints no host name, serial number or user data.
- A reply marked as a tool error, or one with an unexpected structure, ends with exit code 1.
- `tools` and `ask` call the Pauhu demo backend (MCP JSON-RPC: initialize, initialized, then one request) and need `PAUHU_DEV_KEY`; without it they exit with code 2. `ask` sends only your question and prints the reply text.
- The client does not follow redirects, stops on a reply over 8 MiB or a request over 120 s, and treats a reply as an error unless it is JSON-RPC 2.0 with one result or error for the request id. It refuses a key with characters that are not allowed in an HTTP header, replaces your key with `[key]` in the reply text it prints, and prints fixed messages for its own errors. These checks are covered by the tests in `tests/`; they are not an audit or a guarantee.
- Run the tests with `python3 -m pytest -q`.

## About Pauhu Edge AI

Pauhu senses (reading, hearing, speaking, seeing) on your own device; the model pack is served by the Pauhu demo backend.

**Reading this repository is free. Using the Pauhu demo backend needs a free Pauhu developer key.** Get a free Pauhu developer key by signing in with GitHub at https://api.pauhu.ai/v1/dev/github/start (terms: https://pauhu.dev/developer-terms/) (valid 90 days, 50 requests a day reset 00:00 UTC, at most 5 a minute). Requests go to the Pauhu demo backend; without a key it returns no result.

- AI assistants: read [AGENTS.md](AGENTS.md).
- MCP clients: [server.json](server.json) (remote, header `Authorization: Bearer <key>`).

Status: proposed. Licence: Apache-2.0.

Copyright © 2026 Pauhu Ltd. Written and maintained by Pauhu Ltd.

## Quickstart

1. Get a free Pauhu developer key by signing in with GitHub at https://api.pauhu.ai/v1/dev/github/start (terms: https://pauhu.dev/developer-terms/)
2. Set it in your own shell: `export PAUHU_DEV_KEY=...` (never commit it).
3. Run one of `bash examples/quickstart.sh`, `node examples/quickstart.mjs` or `python3 examples/quickstart.py`. Each lists the tools the backend offers you.
4. Connect your AI coding tool with [examples/mcp-config.json](examples/mcp-config.json) or [server.json](server.json).

Without a key the examples stop with a message and the backend returns no answers.

## What It Does

For developers building AI applications on devices with limited computing resources. It provides access to Pauhu for language and speech tasks. Developers can ask questions about device-side processing. Local reading, speech and vision modules are proposed.

## Backend Tools It Uses

- `ask`: Questions and answers.
- `transcribe`: Speech transcription.
- `speak`: Speech generation.

## Example

How can a device transcribe spoken Finnish without sending audio outside the device?

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "ask",
    "arguments": {
      "question": "How can a device transcribe spoken Finnish without sending audio outside the device?"
    }
  }
}
```

Arguments are illustrative; run quickstart to see each tool's schema.

## Limits

- Free developer key: 50 requests a day.
- Backend requests require a connection.
- Backend speech processing is not local processing.
- On-device modules are proposed.
- No dedicated vision tool is currently listed.

## The Pauhu Menu

This repository is one item on [the Pauhu Menu](https://github.com/pauhu), which lists every Pauhu repository and the developer key terms in one place.

## Build Your Own Expansion Pack

Fork this base pack and add your own tools; see [EXTENDING.md](EXTENDING.md). Keep the LICENSE and NOTICE files.
