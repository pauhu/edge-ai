# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
import json, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from pauhu_edge import cli

INIT = '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'
ARGS = lambda *x: ["ask", "q"]


class Srv:
    """Local MCP-like server; script(handler, n, body) writes the reply."""
    def __init__(self, script):
        outer = self
        outer.seen = []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((dict(self.headers), body))
                script(self, len(outer.seen), body)
        self.httpd = HTTPServer(("localhost", 0), H)
        self.url = "http://localhost:%d/mcp" % self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()


def send(h, code, text, ctype="application/json", extra=()):
    data = text.encode()
    h.send_response(code)
    h.send_header("Content-Type", ctype); h.send_header("Content-Length", str(len(data)))
    h.send_header("Mcp-Session-Id", "s1")
    for k, v in extra:
        h.send_header(k, v)
    h.end_headers(); h.wfile.write(data)


def good(h, n, body, tail='{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"fine"}]}}'):
    if n == 1:
        send(h, 200, INIT)
    elif n == 2:
        send(h, 202, "")
    else:
        send(h, 200, tail)


@pytest.fixture
def srv(monkeypatch):
    made = []
    def make(script):
        s = Srv(script); made.append(s)
        monkeypatch.setattr(cli, "ENDPOINT", s.url)
        monkeypatch.setenv("PAUHU_DEV_KEY", "SECRETKEY")
        return s
    yield make
    for s in made:
        s.close()


def test_transport_happy_and_protocol_header(srv, capsys):
    s = srv(good)
    assert cli.main(ARGS()) == 0
    assert "fine" in capsys.readouterr().out
    low = [{k.lower(): v for k, v in h.items()} for h, _ in s.seen]
    assert "mcp-protocol-version" not in low[0]
    assert low[2]["mcp-protocol-version"] == "2025-06-18" and low[2]["mcp-session-id"] == "s1"


def test_key_redacted_from_error_and_reply(srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"error":{"code":1,"message":"bad Bearer SECRETKEY"}}'))
    assert cli.main(ARGS()) == 1
    cap = capsys.readouterr()
    assert "SECRETKEY" not in cap.err + cap.out and "[key]" in cap.err


def test_key_redacted_from_good_reply(srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"echo SECRETKEY"}]}}'))
    assert cli.main(ARGS()) == 0
    assert "SECRETKEY" not in capsys.readouterr().out


def test_http_error_body_not_shown(srv, capsys):
    srv(lambda h, n, b: send(h, 500, "oops SECRETKEY"))
    assert cli.main(ARGS()) == 1
    cap = capsys.readouterr()
    assert "SECRETKEY" not in cap.err and "500" in cap.err


def test_redirect_not_followed(srv, capsys):
    other = Srv(lambda h, n, b: send(h, 200, INIT))
    try:
        srv(lambda h, n, b: send(h, 302, "", extra=[("Location", other.url)]))
        assert cli.main(ARGS()) == 1
        assert other.seen == []
        assert "redirect" in capsys.readouterr().err
    finally:
        other.close()


def test_reply_too_large(srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "MAX_REPLY", 1000)
    srv(lambda h, n, b: send(h, 200, " " * 5000))
    assert cli.main(ARGS()) == 1
    assert "too large" in capsys.readouterr().err


def test_deadline(srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "DEADLINE", 0.3)
    srv(lambda h, n, b: time.sleep(1.5))
    assert cli.main(ARGS()) == 1
    assert "too long" in capsys.readouterr().err


C = '"content":[{"type":"text","text":"ok"}]'
NO_SINGLE = "no single reply"
@pytest.mark.parametrize("tail,err", [
    ('{"jsonrpc":"2.0","id":7,"result":{%s}}' % C, NO_SINGLE),                    # wrong id
    ('{"jsonrpc":"2.0","id":2,"result":{%s,"x":NaN}}' % C, "unreadable"),         # NaN
    ('{"jsonrpc":"2.0","id":2,"result":{%s,"x":1e999}}' % C, "unreadable"),       # overflow
    ('', NO_SINGLE),                                                              # empty
    ('{"jsonrpc":"1.0","id":2,"result":{%s}}' % C, "not JSON-RPC 2.0"),           # wrong version
    ('[{"jsonrpc":"2.0","id":2,"result":{%s}},{"jsonrpc":"2.0","id":2,"result":{%s}}]' % (C, C), NO_SINGLE),  # duplicate id
    ('{"jsonrpc":"2.0","id":2,"result":{%s},"error":{}}' % C, "exactly one"),     # both, empty error object
    ('{"jsonrpc":"2.0","id":2,"id":2,"result":{%s}}' % C, "unreadable"),          # duplicate member
    ('{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"\\ud800"}]}}', "unreadable"),  # lone surrogate
    ('{"jsonrpc":"2.0","id":2,"result":{%s' % C, "unreadable"),                   # malformed JSON
    ("[" * 100000, "unreadable"),                                                 # deep nesting
    ('data: {"jsonrpc":"2.0","id":2,"result":{%s}}' % C, "incomplete event"),     # event not terminated
])
def test_strict_replies(srv, capsys, tail, err):
    srv(lambda h, n, b: good(h, n, b, tail))
    assert cli.main(ARGS()) == 1
    assert err in capsys.readouterr().err


def test_protocol_mismatch(srv, capsys):
    srv(lambda h, n, b: send(h, 200, '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"1999-01-01"}}'))
    assert cli.main(ARGS()) == 1
    assert "protocol" in capsys.readouterr().err


def test_escaped_key_redacted(srv, monkeypatch, capsys):
    key = 'sec"ret\\k'
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    srv(lambda h, n, b: good(h, n, b, json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "echo " + key}], key: 1}})))
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    assert cli.main(ARGS()) == 0
    o = capsys.readouterr().out
    assert 'sec"ret' not in o and 'sec\\"ret' not in o and "[key]" in o


def test_invalid_utf8(srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = b'{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"a\xffb"}]}}'
        h.send_response(200); h.send_header("Content-Length", str(len(data))); h.end_headers(); h.wfile.write(data)
    srv(script)
    assert cli.main(ARGS()) == 1
    assert "is not UTF-8" in capsys.readouterr().err


@pytest.mark.parametrize("code,body", [(200, ""), (202, "{}"), (500, "")])
def test_notification_reply_checked(srv, code, body):
    def script(h, n, b):
        if n == 1: send(h, 200, INIT)
        elif n == 2: send(h, code, body)
        else: send(h, 200, '{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"late"}]}}')
    s = srv(script)
    assert cli.main(ARGS()) == 1
    assert len(s.seen) == 2  # the third request was never made


VALID = b'{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"x"}]}}'


def test_truncated_body(srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        h.send_response(200); h.send_header("Content-Length", "500"); h.end_headers()
        h.wfile.write(VALID); h.wfile.flush(); h.close_connection = True
    srv(script)
    assert cli.main(ARGS()) == 1
    assert "broke off" in capsys.readouterr().err


def test_slow_streaming_body_hits_deadline(srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "DEADLINE", 0.5)
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        h.send_response(200); h.send_header("Content-Length", "100000"); h.end_headers()
        try:
            for _ in range(40):
                h.wfile.write(b" " * 10); h.wfile.flush(); time.sleep(0.1)
        except OSError:
            pass
    srv(script)
    assert cli.main(ARGS()) == 1
    assert "too long" in capsys.readouterr().err


def test_chunked_reply_ok(srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = b'{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"chunky"}]}}'
        h.send_response(200); h.send_header("Transfer-Encoding", "chunked"); h.end_headers()
        for part in (data[:10], data[10:]):
            h.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
        h.wfile.write(b"0\r\n\r\n")
    srv(script)
    assert cli.main(ARGS()) == 0
    assert "chunky" in capsys.readouterr().out


def test_chunked_missing_final_chunk(srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = VALID
        h.send_response(200); h.send_header("Transfer-Encoding", "chunked"); h.end_headers()
        h.wfile.write(b"%x\r\n%s\r\n" % (len(data), data)); h.wfile.flush(); h.close_connection = True
    srv(script)
    assert cli.main(ARGS()) == 1
    assert "broke off" in capsys.readouterr().err


@pytest.mark.parametrize("cmd", ["ask", "tools"])
def test_transport_valueerror_not_printed(monkeypatch, capsys, cmd):
    key = "SEC\\RET"
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    def boom(*a, **k):
        raise ValueError("bad " + repr(key))  # shows SEC\\\\RET, which plain replace misses
    monkeypatch.setattr(cli, "_open", boom)
    assert cli.main(ARGS() if cmd == "ask" else ["tools"]) == 1
    assert capsys.readouterr().err.strip() == "error: the request could not be built"


def test_parse_rejects_lone_surrogate():
    with pytest.raises(cli.McpError):
        cli.parse('{"jsonrpc":"2.0","id":2,"result":{"x":"\\ud800"}}', 2)


def test_device_offline_and_no_identity(monkeypatch, capsys):
    import socket
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("network used"))
    monkeypatch.delenv("PAUHU_DEV_KEY", raising=False)
    assert cli.main(["device"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert set(d) == {"os", "os_release", "machine", "cpu_count", "memory_mib", "python"}
    import platform
    assert platform.node() not in json.dumps(d) or platform.node() == ""


def test_tools_lists(srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        send(h, 200, '{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"ask"}]}}')
    s = srv(script)
    assert cli.main(["tools"]) == 0
    assert '"ask"' in capsys.readouterr().out
    assert s.seen[2][1]["method"] == "tools/list"


def test_ask_prints_text_and_sends_question(srv, capsys):
    s = srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"hello there"}]}}'))
    assert cli.main(["ask", "what?"]) == 0
    assert capsys.readouterr().out.strip() == "hello there"
    p = s.seen[2][1]["params"]
    assert p == {"name": "ask", "arguments": {"question": "what?"}}


@pytest.mark.parametrize("cmd", [["tools"], ["ask", "q"]])
def test_bad_header_key(monkeypatch, capsys, cmd):
    monkeypatch.setenv("PAUHU_DEV_KEY", "abc\ndef\\x")
    monkeypatch.setattr(cli, "post", lambda *a, **k: pytest.fail("network called"))
    assert cli.main(cmd) == 2
    e = capsys.readouterr().err
    assert "abc" not in e and "def" not in e


@pytest.mark.parametrize("cmd", [["tools"], ["ask", "q"]])
def test_missing_key_exits_2(monkeypatch, cmd):
    monkeypatch.delenv("PAUHU_DEV_KEY", raising=False)
    assert cli.main(cmd) == 2


def test_argparse_error_does_not_echo_key(monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "SECRETKEY")
    with pytest.raises(SystemExit) as e:
        cli.main(["SECRETKEY"])
    assert e.value.code == 2 and "SECRETKEY" not in capsys.readouterr().err


import os, platform, subprocess, sys


def _dev(monkeypatch, capsys, **over):
    for k, v in over.items():
        monkeypatch.setattr(*v) if isinstance(v, tuple) else None
    assert cli.main(["device"]) == 0
    return json.loads(capsys.readouterr().out)


def test_device_env_contaminated_machine(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: 'AMD64 sec"re\\t')
    monkeypatch.setattr(platform, "system", lambda: "Linux host-name")
    monkeypatch.setattr(platform, "release", lambda: "workstation-alice-123")
    d = _dev(monkeypatch, capsys)
    assert d["machine"] == "unknown" and d["os"] == "unknown" and d["os_release"] is None


@pytest.mark.parametrize("rel,want", [("5.15.0-168-generic", "5.15.0"), ("23.1", "23.1"), ("alice-5.1", None), ("", None)])
def test_device_release_numeric_only(monkeypatch, capsys, rel, want):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "release", lambda: rel)
    assert _dev(monkeypatch, capsys)["os_release"] == want


def test_device_windows_never_calls_uname_or_shell(monkeypatch, capsys):
    def no(*a, **k):
        pytest.fail("uname, shell or platform call used on Windows")
    for name in ("uname", "system", "release", "machine", "version", "win32_ver"):
        monkeypatch.setattr(platform, name, no)
    monkeypatch.setattr(subprocess, "Popen", no)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "getwindowsversion", lambda: type("W", (), {"major": 10, "minor": 0, "build": 19045})(), raising=False)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    d = _dev(monkeypatch, capsys)
    assert (d["os"], d["os_release"], d["machine"]) == ("Windows", "10.0.19045", "AMD64")
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", 'AMD64 sec"re\\t')
    assert _dev(monkeypatch, capsys)["machine"] == "unknown"


@pytest.mark.parametrize("m", ["x86_64", "AMD64", "arm64", "aarch64"])
def test_device_known_arch_kept(monkeypatch, capsys, m):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: m)
    assert _dev(monkeypatch, capsys)["machine"] == m


@pytest.mark.parametrize("fn", [
    lambda n: -1, lambda n: (_ for _ in ()).throw(OSError("x")), lambda n: (_ for _ in ()).throw(ValueError("x")),
    lambda n: 0])
def test_device_bad_sysconf_gives_null(monkeypatch, capsys, fn):
    monkeypatch.setattr(os, "sysconf", fn, raising=False)
    assert _dev(monkeypatch, capsys)["memory_mib"] is None


@pytest.mark.parametrize("bad", ["SC_PHYS_PAGES", "SC_PAGE_SIZE"])
def test_device_single_negative_sysconf(monkeypatch, capsys, bad):
    monkeypatch.setattr(os, "sysconf", lambda n: -1 if n == bad else 4096, raising=False)
    assert _dev(monkeypatch, capsys)["memory_mib"] is None


def test_device_missing_sysconf_and_cpu(monkeypatch, capsys):
    monkeypatch.delattr(os, "sysconf", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    d = _dev(monkeypatch, capsys)
    assert d["memory_mib"] is None and d["cpu_count"] is None


def test_device_no_subprocess_no_network(monkeypatch, capsys):
    import socket
    def no(*a, **k):
        pytest.fail("subprocess or network used")
    monkeypatch.setattr(subprocess, "Popen", no)
    monkeypatch.setattr(socket, "socket", no)
    d = _dev(monkeypatch, capsys)
    assert d["memory_mib"] is None or d["memory_mib"] > 0


def test_positive_sse_reply(srv, capsys):
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"streamed"}]}}\n\n'
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        send(h, 200, sse, "text/event-stream")
    srv(script)
    assert cli.main(["ask", "q"]) == 0
    assert capsys.readouterr().out.strip() == "streamed"


def test_bearer_header_on_all_requests(srv):
    s = srv(good)
    assert cli.main(["ask", "q"]) == 0
    assert len(s.seen) == 3
    for h, _ in s.seen:
        assert {k.lower(): v for k, v in h.items()}["authorization"] == "Bearer SECRETKEY"


@pytest.mark.parametrize("content", ['[]', '[{}]', '[{"type":"text","text":5}]', '[{"type":"image","text":"x"}]', '5', 'true', '"x"', '[1]', '[null]', '{"a":1}'])
def test_malformed_content_fixed_error(srv, capsys, content):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{"content":%s}}' % content))
    assert cli.main(["ask", "q"]) == 1
    assert capsys.readouterr().err.strip() == "error: the server reply has an unexpected structure"


def test_is_error_exits_nonzero(srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{"isError":true,"content":[{"type":"text","text":"tool failed"}]}}'))
    assert cli.main(["ask", "q"]) == 1
    cap = capsys.readouterr()
    assert "tool failed" in cap.err and cap.out == ""


def test_missing_content_key(srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{}}'))
    assert cli.main(["ask", "q"]) == 1
    assert capsys.readouterr().err.strip() == "error: the server reply has an unexpected structure"
