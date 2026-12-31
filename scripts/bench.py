"""Worker for regression.py. Run in a new sandbox on the test computer."""
from html import escape
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree

import yaml

WORK = Path.cwd()
HOST = WORK / "host" / "sw_usb_exerciser"
TESTS = HOST / "tests"


def build(source, directory, jobs, options, *targets):
    log = WORK / f"{directory.name}.log"
    print(f"Build {source.name} {directory.name}: {log}", flush=True)
    with log.open("w") as output:
        for command in (["cmake", "-G", "Unix Makefiles", "-S", source, "-B", directory, *options],
                        ["xmake", "-C", directory, f"-j{jobs}", *targets]):
            result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT)
            if result.returncode:
                print("\n".join(log.read_text(errors="replace").splitlines()[-35:]), file=sys.stderr)
                sys.exit(result.returncode)


def build_images(job, suite):
    jobs = job["bench"]["jobs"]
    build(HOST, WORK / "build-host", jobs, suite["host_options"])
    app = WORK / "device" / suite["device_app"]
    for name, variant in suite["images"].items():
        target = variant.get("target", suite["target"])
        image = app / "bin" / target / f"{app.name}_{target}.xe"
        # XCommon CMake also writes pre-compilation analysis into the source
        # tree. A new CMake build directory alone can reuse another variant's
        # XC analysis, even when the compiler definitions have changed.
        directory = WORK / f"build-{name}"
        image.unlink(missing_ok=True)
        build(app, directory, jobs, ["-DEXTRA_BUILD_FLAGS=" + ";".join(variant["flags"])], target)
        shutil.copyfile(image, WORK / f"{name}.xe")
        analysis = app / f".build_{target}"
        if analysis.exists():
            analysis.rename(directory / analysis.name)
    revisions = job["sources"].copy()
    for side in ("host", "device"):
        for repo in sorted((WORK / side).glob("lib_*")):
            key = repo.relative_to(WORK).as_posix()
            if key not in revisions:
                revisions[key] = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"],
                                                         text=True).strip()
    (WORK / "revisions.json").write_text(json.dumps(revisions, indent=2) + "\n")


def environment(job, suite):
    bench = job["bench"]
    env = os.environ.copy()
    env.update(EXERCISER_SUITE=job["suite"], BEAGLE_SERIAL=bench["beagle"],
               PYTHONPATH=os.path.expanduser(bench["beagle_api"]),
               XUH_REPORT_DIR=os.path.expanduser(bench["report_dir"]),
               XUH_REPORT_URL=bench.get("report_url", ""), XUH_SESSION_INDEX=str(WORK / "sessions.jsonl"))
    revisions = json.loads((WORK / "revisions.json").read_text())
    host = [key for key in revisions if key.startswith("host/") and
            (key in job["sources"] or key == "host/lib_xuh")]
    device = [key for key in job["sources"] if key.startswith("device/")]

    def label(keys):
        return " / ".join(f"{Path(k).name} {revisions[k][:8]}" for k in keys)

    env["XUH_HOST_REV"] = label(host)
    for name, variant in suite["images"].items():
        key = variant["variable"]
        env[key + "_XE"] = str(WORK / f"{name}.xe")
        env[key + "_REV"] = f"{label(device)} / {name}"
    return env


def run_tests(job, suite):
    bench = job["bench"]
    env = environment(job, suite)
    command = [sys.executable, "-m", "pytest", job["suite"], "-v", "--tb=short", *job["pytest"],
               "--junitxml=pytest_result.xml", f"--basetemp={WORK / 'tmp'}"]
    # An SSH session can run during a macOS maintenance wake. If the Mac
    # sleeps again, the analyser's native USB read can block indefinitely.
    if sys.platform == "darwin":
        command = ["/usr/bin/caffeinate", "-is", *command]
    if "host_adapter" in bench:
        env.update(XUH_HOST_ADAPTER=bench["host_adapter"], XUH_DEVICE_ADAPTER=bench["device_adapter"])
    if not env.get("XUH_HOST_ADAPTER") or not env.get("XUH_DEVICE_ADAPTER"):
        sys.exit("Specify both XTAG adapter IDs")
    result = subprocess.run(command, cwd=TESTS, env=env)
    xml = TESTS / "pytest_result.xml"
    if not xml.is_file():
        return result.returncode or 1
    cases = ElementTree.parse(xml).findall(".//testcase")
    index = WORK / "sessions.jsonl"
    sessions = [json.loads(line) for line in index.read_text().splitlines()] if index.exists() else []
    publish(job, cases, sessions)
    if result.returncode:
        return result.returncode
    if (not sessions or any(s["result"] != "PASS" for s in sessions)
            or any(c.find("skipped") is not None for c in cases)):
        print("Incomplete hardware regression: check the session reports and skipped tests.", file=sys.stderr)
        return 1
    return 0


def publish(job, cases, sessions):
    bench = job["bench"]
    root = Path(bench["report_dir"]).expanduser()
    folder = root / "test-report" / WORK.name
    folder.mkdir(parents=True, exist_ok=False)
    for path in (WORK / "revisions.json", TESTS / "pytest_result.xml", TESTS / "pytest_result.inc"):
        if path.exists():
            shutil.copyfile(path, folder / path.name)
    links = {s["test"]: s["id"] for s in sessions}
    rows = []
    for case in cases:
        name = case.attrib["name"]
        status = next((tag for tag in ("error", "failure", "skipped") if case.find(tag) is not None), "passed")
        text = escape(name)
        if name in links:
            text = f'<a href="../../{links[name]}/index.html">{text}</a>'
        rows.append(f"<tr><td>{text}</td><td>{status}</td></tr>")
    title = f"USB exerciser · {escape(job['suite'])} · {WORK.name}"
    (folder / "index.html").write_text(
        f'<!doctype html><meta charset="utf-8"><title>{title}</title>'
        '<style>body{font:16px system-ui;margin:3%}td{padding:5px 15px}tr:nth-child(odd){background:#eff5fa}</style>'
        f'<h1>{title}</h1><p>{len(cases)} cases · {len(sessions)} hardware sessions · '
        '<a href="revisions.json">Firmware revisions</a> · <a href="pytest_result.xml">JUnit results</a></p>'
        '<table><tr><th>Test case</th><th>Result</th></tr>' + "\n".join(rows) + "</table>")
    url = bench.get("report_url", "").rstrip("/")
    print("Run report:", f"{url}/test-report/{WORK.name}/index.html" if url else folder / "index.html")


def main():
    args = sys.argv[1:]
    if args == ["build"]:
        job = json.load(sys.stdin)
        (WORK / "job.json").write_text(json.dumps(job, indent=2))
    elif args == ["test"]:
        job = json.loads((WORK / "job.json").read_text())
    else:
        sys.exit("Select build or test")
    suite = yaml.safe_load((TESTS / job["suite"] / "suite.yml").read_text())
    if args == ["build"]:
        build_images(job, suite)
        if job["build_only"]:
            print((WORK / "revisions.json").read_text())
        return 0
    return run_tests(job, suite)


if __name__ == "__main__":
    sys.exit(main())
