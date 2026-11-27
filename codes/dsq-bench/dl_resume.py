#!/usr/bin/env python
"""Resumable download through the local proxy (schannel curl fails TLS here)."""
import os
import sys
import time
import urllib.request

URL = sys.argv[1]
OUT = sys.argv[2]
PROXY = "http://127.0.0.1:7897"
handlers = [urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})]
opener = urllib.request.build_opener(*handlers)

while True:
    have = os.path.getsize(OUT) if os.path.exists(OUT) else 0
    req = urllib.request.Request(URL, headers={"Range": f"bytes={have}-", "User-Agent": "dl/1.0"})
    try:
        with opener.open(req, timeout=60) as r, open(OUT, "ab" if have else "wb") as f:
            if have and r.status not in (206, 200):
                print("unexpected status", r.status)
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        print("done", os.path.getsize(OUT), flush=True)
        break
    except Exception as e:
        print("retry", os.path.getsize(OUT) if os.path.exists(OUT) else 0, repr(e)[:120], flush=True)
        time.sleep(10)
