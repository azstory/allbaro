"""Open an installed Allbaro server on this PC."""
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener
import webbrowser

import server

ADDRESS = "http://127.0.0.1:8790/"


def active_mode():
    try:
        with build_opener(ProxyHandler({})).open(ADDRESS + "api/session-status", timeout=0.5) as response:
            status = json.load(response)
            return status.get("scan_mode", "ai") if "login" in status else None
    except (OSError, ValueError):
        return None


def launch(mode):
    existing = active_mode()
    if existing == mode:
        webbrowser.open(ADDRESS)
        return 0
    if existing is not None:
        print("다른 버전이 실행 중입니다. 등록을 마친 뒤 기존 서버 창을 닫고 다시 실행하세요.")
        input("Enter를 누르면 이 창을 닫습니다.")
        return 1

    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(Path(__file__).resolve()))
    command.extend(["--serve", "--register"])
    if mode == "manual":
        command.append("--manual")
    try:
        with subprocess.Popen(command) as process:
            try:
                for _ in range(40):
                    if process.poll() is not None:
                        break
                    if active_mode() == mode:
                        webbrowser.open(ADDRESS)
                        return process.wait()
                    time.sleep(0.25)
                print("도우미 서버를 열지 못했습니다. 포트 8790을 사용하는 기존 서버 창을 확인해 주세요.")
                input("Enter를 누르면 이 창을 닫습니다.")
            finally:
                if process.poll() is None:
                    process.terminate()
            return process.returncode or 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        del sys.argv[1]
        raise SystemExit(server.main())
    raise SystemExit(launch("manual" if sys.argv[1:2] == ["--manual"] else "ai"))
