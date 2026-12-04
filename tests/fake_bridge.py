#!/usr/bin/env python3
"""A fake interactive pi + bridge for tests. Argv follows the real pi command line
(``--session-id``, ``--factory-bridge``); behaviour comes from $FAKE_BRIDGE (JSON):

    {"behavior": "success|error|hang|exit|owner|foreign", "text": "...", "usage": {...}}
"""

import json
import os
import socket
import sys
import time

argv = sys.argv
sid = argv[argv.index("--session-id") + 1]
path = argv[argv.index("--factory-bridge") + 1]
spec = json.loads(os.environ.get("FAKE_BRIDGE", "{}"))
behavior = spec.get("behavior", "success")
usage = {"fake-model": {"input": 10, "output": 5, "cache_read": 0, "cache_write": 0, "total": 15}}
usage["fake-model"].update(spec.get("usage", {}))

if behavior == "foreign":  # a connection with the wrong session id, then the real one
    bad = socket.socket(socket.AF_UNIX)
    bad.connect(path)
    bad.sendall(b'{"type":"hello","session_id":"other","pid":1}\n')
if behavior == "never":
    time.sleep(60)
s = socket.socket(socket.AF_UNIX)
s.connect(path)
f = s.makefile("rw")


def send(o):
    f.write(json.dumps(o) + "\n")
    f.flush()


send({"type": "hello", "session_id": sid, "session_file": "/tmp/x.jsonl", "pid": os.getpid()})
for line in f:
    m = json.loads(line)
    if m["type"] == "shutdown":
        send({"type": "bye"})
        sys.exit(0)
    if m["type"] == "abort":
        send(
            {
                "type": "settled",
                "id": m.get("id"),
                "ok": False,
                "stop_reason": "aborted",
                "text": "",
                "usage": {},
            }
        )
    if m["type"] != "prompt":
        continue
    send({"type": "activity", "text": "working"})
    if behavior == "exit":
        os._exit(3)
    if behavior == "hang":
        continue
    if behavior == "owner":
        send(
            {"type": "settled", "ok": True, "stop_reason": "stop", "text": "owner", "usage": usage}
        )
    if behavior == "error":
        send(
            {
                "type": "settled",
                "id": m["id"],
                "ok": False,
                "stop_reason": "error",
                "error": "boom",
                "text": "",
                "usage": usage,
            }
        )
    else:
        send(
            {
                "type": "settled",
                "id": m["id"],
                "ok": True,
                "stop_reason": "stop",
                "text": spec.get("text", "done"),
                "usage": usage,
            }
        )
