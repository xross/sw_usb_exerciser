"""Publish a session atomically, including failed and partial captures."""
from datetime import datetime, timezone
import gzip
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4


def revision():
    try:
        return subprocess.check_output(["git", "-C", Path(__file__).parent, "describe", "--always", "--dirty"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def archive(source, root, config, error, template, index_trace):
    now = datetime.now(timezone.utc)
    name = now.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]
    root.mkdir(parents=True, exist_ok=True)
    out = root / ("." + name)
    out.mkdir()
    trace, log = source / "beagle.tsv", source / "host.log"
    captured = datetime.fromtimestamp(trace.stat().st_mtime, timezone.utc) if trace.exists() else now
    summary = dict(config, id=name, date=now.isoformat(timespec="seconds"),
                   captured=captured.isoformat(timespec="seconds"),
                   result="FAIL" if error else "PASS", error=str(error or ""))
    if log.exists():
        shutil.copyfile(log, out / "host.log")
        summary["host"] = log.read_text(errors="replace")[-64000:]
    if (source / "beagle.log").exists():
        shutil.copyfile(source / "beagle.log", out / "beagle.log")
        summary["captureLog"] = "beagle.log"
    if trace.exists():
        with trace.open("rb") as src, gzip.open(out / "beagle.tsv.gz", "wb", compresslevel=1) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        try:
            index_trace(trace, out, summary)
        except ValueError as exc:
            summary["result"] = "FAIL"
            summary["error"] += f" {exc}"
    match = re.search(r"microframe (\d+)", summary["error"], re.I)
    summary["failureTick"] = int(match[1]) if match else None
    if match:
        for page in summary.get("pages", []):
            if page[0] <= summary["failureTick"] <= page[1]:
                page[5] = True
    data = json.dumps(summary, ensure_ascii=False)
    (out / "summary.json").write_text(data)
    fields = {"RESULT": summary["result"], "DATE": summary["date"],
              "HOST": escape(summary.get("host", "No host log")), "DATA": data.replace("<", "\\u003c")}
    html = re.sub(r"@(RESULT|DATE|HOST|DATA)@", lambda m: fields[m[1]], template.read_text())
    (out / "index.html").write_text(html)
    out.rename(root / name)
    if index := os.getenv("XUH_SESSION_INDEX"):
        test = os.environ["PYTEST_CURRENT_TEST"].rsplit("::", 1)[-1].removesuffix(" (call)")
        with Path(index).open("a") as stream:
            stream.write(json.dumps(dict(test=test, id=name, result=summary["result"])) + "\n")
    print(f"USB report: {root / name / 'index.html'}")
    return summary
