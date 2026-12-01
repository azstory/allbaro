"""Fast-forward the checkout and request a graceful restart when idle."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys

RESTART = 75
ROOT = Path(__file__).resolve().parent


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=45)


def monitor(server, stop):
    delay = 300
    while not stop.wait(delay):
        delay = 300
        try:
            branch = git("branch", "--show-current")
            if branch.returncode or branch.stdout.strip() != "main":
                continue
            changes = git("status", "--porcelain", "--untracked-files=no")
            if changes.returncode or changes.stdout.strip():
                print("자동 업데이트 대기: Git에서 관리하는 파일이 수정돼 있습니다.", flush=True)
                continue
            fetch = git("fetch", "--quiet", "origin", "main")
            if fetch.returncode:
                print("GitHub 업데이트 확인 실패. 다음 확인 때 다시 시도합니다.", flush=True)
                continue
            local = git("rev-parse", "HEAD")
            remote = git("rev-parse", "FETCH_HEAD")
            if local.returncode or remote.returncode or local.stdout == remote.stdout:
                continue
            if not server.slot.acquire(blocking=False):
                delay = 30
                continue
            registry = server.registration
            try:
                with registry.lock, ExitStack() as locks:
                    entries = list(registry.items.values())
                    for entry in entries:
                        locks.enter_context(entry.lock)
                    if any(entry.state and entry.state["status"] in ("queued", "running") for entry in entries):
                        delay = 30
                        continue
                    if stop.is_set():
                        return
                    merge = git("merge", "--ff-only", remote.stdout.strip())
                    if merge.returncode:
                        print("자동 업데이트를 적용하지 못했습니다. 기존 버전으로 계속 실행합니다.", flush=True)
                        continue
                    registry.closed = True
                    for entry in entries:
                        entry.ready = False
                        entry.stop.set()
                    server.restart_requested = True
                print("GitHub 업데이트 적용 완료. 올바로 서버를 다시 시작합니다.", flush=True)
                server.shutdown()
                return
            finally:
                server.slot.release()
        except (OSError, subprocess.SubprocessError) as error:
            print(f"자동 업데이트 확인 실패: {error}", file=sys.stderr, flush=True)
