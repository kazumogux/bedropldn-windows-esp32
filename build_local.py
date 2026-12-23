"""Local build for bedropldn-windows-esp32 on Kazuma's VMM.

Replaces build-local.bat (retired 2026-12-23 after repeated cmd.exe
failures). Mirrors .github/workflows/build-exe.yml:
  [1/3] host unit tests
  [2/3] firmware images for ESP32-S3 / ESP32-S2 Mini / ESP32-S3 Super Mini
  [3/3] PyInstaller exe + zip via packaging\\build-exe.bat

Run by C:\\bedrop-build\\worker.py in its own console window. Output is
teed (single writer: this process) to the console and to
C:\\bedrop-build\\logs\\bedropldn-<timestamp>.log. Progress is reported to
C:\\bedrop-build\\status\\bedropldn.json (atomic replace).
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_HOME = Path(r"C:\bedrop-build")
LOG_DIR = BUILD_HOME / "logs"
STATUS_DIR = BUILD_HOME / "status"
TMP_BASE = BUILD_HOME / "tmp"
PROJECT = "bedropldn"
IDF_VERSION = "v6.1.1"

TS = datetime.now().strftime("%Y%m%d-%H%M%S")
LOG_PATH = LOG_DIR / f"{PROJECT}-{TS}.log"
STATUS_PATH = STATUS_DIR / f"{PROJECT}.json"

_log_fh = None


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def write_status(state: str, step: str, **extra) -> None:
    data = {
        "project": PROJECT,
        "state": state,
        "step": step,
        "started_at": STARTED_AT,
        "heartbeat_at": now_iso(),
        "log": str(LOG_PATH),
        **extra,
    }
    try:
        STATUS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, STATUS_PATH)
    except OSError:
        pass


def emit(line: str) -> None:
    print(line, flush=True)
    if _log_fh is not None:
        try:
            _log_fh.write(line + "\n")
            _log_fh.flush()
        except OSError:
            pass


class StepFailed(Exception):
    pass


def run_step(step: str, cmd: list, cwd: Path, timeout: int,
             no_output_timeout: int = 300, ok_codes=(0,)) -> None:
    """Run one command, teeing output to console+log. Raises StepFailed."""
    write_status("running", step)
    emit(f"--- {step}: {' '.join(str(c) for c in cmd)}")
    proc = subprocess.Popen(
        [str(c) for c in cmd], cwd=str(cwd),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, text=True, errors="replace",
        bufsize=1,
    )
    q: "queue.Queue" = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:
                q.put(line)
        except Exception:
            pass
        q.put(None)

    threading.Thread(target=reader, daemon=True).start()
    started = time.monotonic()
    last_output = started
    last_beat = started
    while True:
        try:
            item = q.get(timeout=1.0)
            if item is None:
                break
            last_output = time.monotonic()
            emit(item.rstrip("\r\n"))
        except queue.Empty:
            pass
        now = time.monotonic()
        if now - last_beat > 15:
            last_beat = now
            write_status("running", step)
        if now - started > timeout:
            emit(f"[ERROR] {step}: overall timeout {timeout}s - killing tree")
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
            raise StepFailed(step)
        if now - last_output > no_output_timeout:
            emit(f"[ERROR] {step}: no output for {no_output_timeout}s - killing tree")
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
            raise StepFailed(step)
    rc = proc.wait()
    if rc not in ok_codes:
        emit(f"[ERROR] {step}: exit code {rc}")
        raise StepFailed(step)
    emit(f"--- {step}: OK")


def find_eim() -> str:
    found = shutil.which("eim")
    if found:
        return found
    base = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Packages"
    for hit in base.glob("Espressif.EIM-CLI_*/eim.exe"):
        return str(hit)
    raise StepFailed("eim.exe not found")


BOARDS = [
    # slug, target, image, boot_offset, merge_args, sdkconfig_arg
    ("esp32s3", "esp32s3", "bedrop-firmware-0.2.0-bedrop.bin", "0x0",
     "--flash_mode dio --flash_freq 80m --flash_size 16MB", None),
    ("esp32s2", "esp32s2", "bedrop-firmware-s2-0.2.0-bedrop.bin", "0x1000",
     "--flash_size 4MB", None),
    ("esp32s3-supermini", "esp32s3", "bedrop-firmware-s3-supermini-0.2.0-bedrop.bin",
     "0x0", "--flash_size 4MB",
     "-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.defaults.esp32s3-supermini"),
]


def build_fw(eim: str, slug: str, target: str, image: str, boot_offset: str,
             merge_args: str, sdkconfig_arg) -> None:
    work = TMP_BASE / f"{PROJECT}-{TS}" / slug
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    def ignore(_dir, names):
        return [n for n in names
                if n in ("build", "bin", "sdkconfig", "sdkconfig.old",
                         "__pycache__")]

    shutil.copytree(ROOT / "firmware", work, dirs_exist_ok=True,
                    ignore=ignore)
    if sdkconfig_arg:
        run_step(f"fw {slug} set-target",
                 [eim, "run", f"idf.py {sdkconfig_arg} set-target {target}",
                  IDF_VERSION], work, timeout=600)
    else:
        run_step(f"fw {slug} set-target",
                 [eim, "run", f"idf.py set-target {target}", IDF_VERSION],
                 work, timeout=600)
    run_step(f"fw {slug} build",
             [eim, "run", "idf.py build", IDF_VERSION], work,
             timeout=1800, no_output_timeout=600)
    (work / "bin").mkdir(exist_ok=True)
    merge_cmd = (
        f"python -m esptool --chip {target} merge_bin -o bin/{image} "
        f"{merge_args} {boot_offset} build/bootloader/bootloader.bin "
        f"0x8000 build/partition_table/partition-table.bin "
        f"0x10000 build/bedrop_esp32_radio.bin"
    )
    run_step(f"fw {slug} merge", [eim, "run", merge_cmd, IDF_VERSION],
             work, timeout=300)
    dest_dir = ROOT / "firmware" / "bin"
    dest_dir.mkdir(parents=True, exist_ok=True)
    src = work / "bin" / image
    if not src.exists():
        emit(f"[ERROR] {image} was not produced")
        raise StepFailed(f"fw {slug} merge")
    shutil.copy2(src, dest_dir / image)
    emit(f"--- fw {slug}: {image} {(dest_dir / image).stat().st_size} bytes copied")


def main() -> int:
    global _log_fh, STARTED_AT
    STARTED_AT = now_iso()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log_fh = LOG_PATH.open("w", encoding="utf-8")
    emit(f"==== bedropldn local build (python) {TS} ====")
    write_status("running", "start")
    try:
        eim = find_eim()
        # [1/3] host unit tests
        venv_py = ROOT / ".venv-build" / "Scripts" / "python.exe"
        if not venv_py.exists():
            run_step("tests venv", [sys.executable, "-m", "venv",
                                    str(ROOT / ".venv-build")], ROOT,
                     timeout=600)
            run_step("tests pip install",
                     [venv_py, "-m", "pip", "install", "-r",
                      "packaging/requirements-build.txt"], ROOT, timeout=900)
        env = dict(os.environ, PYTHONPATH="host")
        emit("--- tests: python -m unittest discover -s tests -v")
        write_status("running", "tests")
        proc = subprocess.run(
            [str(venv_py), "-m", "unittest", "discover", "-s", "tests"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            errors="replace", timeout=900)
        for line in (proc.stdout + proc.stderr).splitlines():
            emit(line)
        if proc.returncode != 0:
            emit("[ERROR] host tests failed")
            raise StepFailed("tests")
        emit("--- tests: OK")
        # [2/3] firmware
        for board in BOARDS:
            build_fw(eim, *board)
        # [3/3] exe + zip
        run_step("exe build",
                 ["cmd", "/c", r"packaging\build-exe.bat"], ROOT,
                 timeout=1200, no_output_timeout=600)
        zip_path = ROOT / "dist" / "bedropldn-windows-esp32.zip"
        if not zip_path.exists():
            emit("[ERROR] dist zip was not produced")
            raise StepFailed("exe build")
        emit(f"==== build OK: {zip_path} ({zip_path.stat().st_size} bytes) ====")
        write_status("done", "complete", exit_code=0,
                     zip=str(zip_path), zip_size=zip_path.stat().st_size)
        return 0
    except StepFailed as exc:
        write_status("failed", str(exc), exit_code=1)
        emit(f"==== build FAILED at step: {exc} ====")
        return 1
    finally:
        if _log_fh is not None:
            _log_fh.close()


STARTED_AT = now_iso()

if __name__ == "__main__":
    raise SystemExit(main())
