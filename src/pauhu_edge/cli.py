# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
"""Edge client: list backend tools, check this device offline, ask the backend a question."""
import argparse, http.client, json, math, os, platform, re, sys, threading, urllib.error, urllib.request

ENDPOINT = "https://mcp.pauhu.ai/mcp"
PROTOCOL = "2025-06-18"
MAX_REPLY = 8 * 1024 * 1024  # bytes
DEADLINE = 120  # seconds for one whole request


class McpError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        raise McpError("the server tried to redirect; refused so the key goes to one place only")


_open = urllib.request.build_opener(_NoRedirect).open


def _read(r, cap):
    buf = b""
    try:
        while len(buf) <= cap:
            chunk = r.read(min(65536, cap + 1 - len(buf)))
            if not chunk:
                break
            buf += chunk
    except (OSError, http.client.HTTPException) as e:
        raise McpError("the server reply broke off (%s)" % type(e).__name__)
    if len(buf) > cap:
        raise McpError("the server reply is too large")
    if (getattr(r, "length", None) or 0) > 0:
        raise McpError("the server reply broke off (incomplete)")
    return buf


def _exchange(body, key, sid, proto):
    h = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
         "Accept": "application/json, text/event-stream"}
    if sid:
        h["Mcp-Session-Id"] = sid
    if proto:
        h["MCP-Protocol-Version"] = proto
    data = json.dumps(body, allow_nan=False).encode()
    try:
        r = _open(urllib.request.Request(ENDPOINT, data, h), timeout=60)
    except ValueError:
        raise McpError("the request could not be built")  # raw text may hold the key
    except urllib.error.HTTPError as e:
        raise McpError("HTTP %d" % e.code)  # the error body is untrusted and not shown
    except http.client.HTTPException as e:
        raise McpError("the server connection broke off (%s)" % type(e).__name__)
    except (urllib.error.URLError, OSError) as e:
        raise McpError("cannot reach the server (%s)" % type(e).__name__)
    with r:
        raw = _read(r, MAX_REPLY)
        if "id" not in body and (r.status != 202 or raw):
            raise McpError("the server did not answer the notification with an empty 202")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise McpError("the server reply is not UTF-8")
        return r.headers.get("Mcp-Session-Id"), text


def post(body, key, sid=None, proto=None):
    """One JSON-RPC POST under one whole-request deadline. Returns (session id, reply text)."""
    box = {}
    def work():
        try:
            box["ok"] = _exchange(body, key, sid, proto)
        except BaseException as e:
            box["err"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start(); t.join(DEADLINE)
    if t.is_alive():
        raise McpError("the server reply took too long")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def _bad_const(c):
    raise ValueError(c)


def _float(x):
    v = float(x)
    if not math.isfinite(v):
        raise ValueError(x)
    return v


def scrub(x, key):
    """Remove the key from every decoded string (and object key) of a JSON value."""
    if isinstance(x, str):
        x.encode("utf-8")  # a lone surrogate raises UnicodeEncodeError (a ValueError)
        return x.replace(key, "[key]") if key else x
    if isinstance(x, list):
        return [scrub(v, key) for v in x]
    if isinstance(x, dict):
        return {scrub(k, key): scrub(v, key) for k, v in x.items()}
    return x


def _members(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("duplicate member")
    return d


def parse(text, want_id, key=""):
    """The JSON-RPC reply with id want_id from an SSE or plain JSON body, key removed.
    Raises McpError on a JSON-RPC error, a bad or incomplete body, or no single matching reply."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if any(t.startswith(k) or ("\n" + k) in t for k in ("event:", "data:", "id:", "retry:")):
        if not t.endswith("\n\n"):
            raise McpError("incomplete event stream")
        msgs = ["\n".join(l[6:] if l[5:6] == " " else l[5:] for l in ev.split("\n") if l.startswith("data:"))
                for ev in t.split("\n\n")]
    else:
        msgs = [t]
    found = []
    try:
        for m in filter(None, (x.strip() for x in msgs)):
            msg = json.loads(m, parse_constant=_bad_const, parse_float=_float, object_pairs_hook=_members)
            for x in msg if isinstance(msg, list) else [msg]:
                if not isinstance(x, dict) or x.get("jsonrpc") != "2.0":
                    raise McpError("the server sent a message that is not JSON-RPC 2.0")
                if "method" not in x and type(x.get("id")) is int and x["id"] == want_id:
                    found.append(scrub(x, key))
    except (ValueError, RecursionError):
        raise McpError("unreadable reply")
    if len(found) != 1:
        raise McpError("the server sent no single reply for this request")
    f = found[0]
    if ("error" in f) == ("result" in f):
        raise McpError("the server reply must hold exactly one of result and error")
    if "error" in f:
        raise McpError(json.dumps(f["error"])[:500])
    if not isinstance(f["result"], dict):
        raise McpError("the server reply has no result")
    return f


def call(key, method, params):
    """initialize, notifications/initialized, then one request; returns the reply as JSON text."""
    sid, text = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "pauhu-edge", "version": "0.1.0"}}}, key)
    if parse(text, 1, key)["result"].get("protocolVersion") != PROTOCOL:
        raise McpError("the server uses a protocol version this client does not support")
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, key, sid, PROTOCOL)
    text = post({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}, key, sid, PROTOCOL)[1]
    return json.dumps(parse(text, 2, key), indent=2, ensure_ascii=False)


ARCHES = {"x86_64", "amd64", "arm64", "aarch64", "i686", "i386", "x86", "armv6l", "armv7l", "armv8l",
          "ppc64le", "ppc64", "s390x", "riscv64", "mips64", "loongarch64"}
SYSTEMS = {"Linux", "Darwin", "Windows", "FreeBSD", "OpenBSD", "NetBSD"}
VERSION = re.compile(r"(\d{1,5})\.(\d{1,5})(?:\.(\d{1,6}))?")


def _known(v, ok):
    return v if isinstance(v, str) and (v in ok or v.lower() in ok) else "unknown"


def _numeric_version(v):
    """major.minor[.patch] from the start of a release string, else None (never other text)."""
    m = VERSION.match(v) if isinstance(v, str) else None
    return ".".join(g for g in m.groups() if g) if m else None


def _system_facts():
    """(os, release, machine). On Windows nothing here may run uname or a shell ('ver')."""
    if sys.platform == "win32":
        try:
            w = sys.getwindowsversion()
            rel = "%d.%d.%d" % (w.major, w.minor, w.build)
        except (AttributeError, TypeError, ValueError):
            rel = None
        return "Windows", rel, _known(os.environ.get("PROCESSOR_ARCHITECTURE"), ARCHES)
    return (_known(platform.system(), SYSTEMS), _numeric_version(platform.release()),
            _known(platform.machine(), ARCHES))


def device_info():
    """What this device has. Local only: no network, no subprocess, no serials, no host name, no user data."""
    mem = None
    try:
        pages, size = os.sysconf("SC_PHYS_PAGES"), os.sysconf("SC_PAGE_SIZE")
        if isinstance(pages, int) and isinstance(size, int) and pages > 0 and size > 0:
            mem = pages * size // (1024 * 1024)
    except (AttributeError, OSError, ValueError):
        mem = None
    cpus = os.cpu_count()
    system, release, machine = _system_facts()
    v = sys.version_info
    return {"os": system, "os_release": release, "machine": machine,
            "cpu_count": cpus if isinstance(cpus, int) and cpus > 0 else None,
            "memory_mib": mem if mem else None, "python": "%d.%d.%d" % (v.major, v.minor, v.micro)}


def reply_text(reply):
    """(text, is_error) from a tools/call reply. Raises McpError on an odd structure."""
    res = reply["result"]
    err = res.get("isError", False)
    content = res.get("content")
    if (not isinstance(err, bool) or not isinstance(content, list) or not content
            or not all(isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)
                       for c in content)):
        raise McpError("the server reply has an unexpected structure")
    return "\n".join(c["text"] for c in content), err


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never echo argv: it may hold a secret
        print("error: invalid command line (try --help)", file=sys.stderr)
        raise SystemExit(2)


def main(argv=None):
    p = _Parser(prog="pauhu-edge")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools", help="list the backend tools")
    sub.add_parser("device", help="print what this device has (offline)")
    a = sub.add_parser("ask", help="ask the backend a question")
    a.add_argument("question")
    args = p.parse_args(argv)
    key_seen = [os.environ["PAUHU_DEV_KEY"]] if os.environ.get("PAUHU_DEV_KEY") else []
    def out(text, err=False):
        for k in key_seen:
            text = text.replace(k, "[key]")
        print(text, file=sys.stderr if err else sys.stdout)
    if args.cmd == "device":
        out(json.dumps(device_info(), indent=2)); return 0
    k = os.environ.get("PAUHU_DEV_KEY")
    if not k:
        print("error: set PAUHU_DEV_KEY (get a free key at https://api.pauhu.ai/v1/dev/github/start)", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[\x21-\x7e]+", k):
        print("error: PAUHU_DEV_KEY has characters that are not allowed in a header", file=sys.stderr)
        return 2
    try:
        if args.cmd == "tools":
            out(call(k, "tools/list", {}))
        else:
            text, is_err = reply_text(json.loads(call(k, "tools/call", {"name": "ask", "arguments": {"question": args.question}})))
            out(text, is_err)
            return 1 if is_err else 0
    except McpError as e:
        out("error: " + str(e), True); return 1
    except ValueError:
        out("error: the request could not be built", True); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
