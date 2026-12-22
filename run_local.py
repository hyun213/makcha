"""내 PC에서 바로 보기: python run_local.py → http://127.0.0.1:8787 (켜져 있는 동안 30분마다 자동 수집)"""
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8787


def loop():
    while True:
        subprocess.run([sys.executable, str(ROOT / "collector" / "collect.py")], cwd=ROOT, check=False)
        time.sleep(30 * 60)


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(ROOT / "site"))).serve_forever()
