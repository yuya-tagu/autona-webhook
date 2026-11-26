"""Build the plugin's exe and the folder a release zip holds.

    python build.py           # bin/webhook.exe (+ bin/_internal) and dist/<id>/
    python build.py --check   # then the SDK's fake-host checks (dev and installed)

1. PyInstaller onedir (``pyinstaller --onedir --name webhook worker.py``;
   never --noconsole: the worker writes its events to stdout) into build/,
   then copied to bin/ (the manifest's entry: bin/webhook.exe).
2. dist/<id>/ gets plugin.json, LICENSE, icon.png and bin/: the folder
   Autona installs as plugins\\<id>\\ (a zip holds it as its one top folder).

bin/, build/ and dist/ are not committed.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(ROOT, "build", "pyinstaller")
BIN = os.path.join(ROOT, "bin")
STAGED_FILES = ("plugin.json", "LICENSE", "icon.png")


def manifest():
    with open(os.path.join(ROOT, "plugin.json"), encoding="utf-8-sig") as file:
        return json.load(file)


def build_exe():
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--onedir", "--name", "webhook", "--noconfirm",
         "--clean", "--distpath", os.path.join(WORK, "dist"),
         "--workpath", os.path.join(WORK, "work"), "--specpath", WORK,
         os.path.join(ROOT, "worker.py")],
        cwd=ROOT, check=True)
    shutil.rmtree(BIN, ignore_errors=True)
    shutil.copytree(os.path.join(WORK, "dist", "webhook"), BIN)
    print(f"built {os.path.join(BIN, 'webhook.exe')}")


def stage():
    plugin_id = manifest()["id"]
    target = os.path.join(ROOT, "dist", plugin_id)
    shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target)
    for name in STAGED_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(target, name))
    shutil.copytree(BIN, os.path.join(target, "bin"))
    print(f"staged {target}")
    return target


def check(staged):
    sdk = os.path.join(ROOT, "autona_plugin.py")
    ok = True
    for args in (["--dev", ROOT], [staged]):
        ok = subprocess.run([sys.executable, sdk, "check", *args], cwd=ROOT).returncode == 0 and ok
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="run the fake host's checks after")
    args = parser.parse_args()
    build_exe()
    staged = stage()
    if args.check and not check(staged):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
