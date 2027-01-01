"""Run a USB regression on a local or SSH-connected bench."""
import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[1]
SUITES = {p.parent.name: p for p in (ROOT / "tests").glob("*/suite.yml")}


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def load_bench(name, adapters):
    path = Path(name) if name.endswith(".yml") else ROOT / "benches" / f"{name}.yml"
    bench = yaml.safe_load(path.read_text())
    if not isinstance(bench, dict):
        raise ValueError(f"{path}: expected a bench configuration")
    host, device = adapters
    for key in ("python", "xtc", "beagle", "beagle_api", "report_dir", host, device):
        if not isinstance(bench.get(key), str) or not bench[key].strip():
            raise ValueError(f"{path}: specify {key} as a string")
    if bench[host] == bench[device]:
        raise ValueError("Select two different boards")
    if not re.fullmatch(r"\d{4}-?\d{6}", bench["beagle"]):
        raise ValueError("Invalid Beagle serial number")
    if type(bench.get("jobs")) is not int or bench["jobs"] < 1:
        raise ValueError("Specify a positive integer for jobs")
    return bench


def command(bench, *args):
    if bench.get("ssh"):
        return ["ssh", "-o", "BatchMode=yes", "--", bench["ssh"], shlex.join(args)]
    return list(args)


def stage(bench, work, sources):
    # Send committed trees only. No bench files, cached builds or local
    # dependencies from either developer sandbox go into the job.
    with TemporaryDirectory() as folder:
        for destination, commit in sources.items():
            repo = ROOT if destination.startswith("host/") else ROOT.parent / Path(destination).name
            archive = Path(folder) / "source.tar.gz"
            subprocess.run(["git", "-C", repo, "archive", "--format=tar.gz", f"--prefix={destination}/",
                            "-o", archive, commit], check=True)
            with archive.open("rb") as data:
                subprocess.run(command(bench, "tar", "-xzf", "-", "-C", work), stdin=data, check=True)


def run_phase(job, work, phase, prefix=()):
    """Run one worker command on the test PC, optionally under a bench launcher."""
    bench = job["bench"]
    setup = r'''
        set -e
        cd "$1"
        export PATH="${2:+$2:}$PATH"
        source "${3/#\~/$HOME}" >/dev/null
        xcc --version
        python="${4/#\~/$HOME}"
        phase="$5"
        shift 5
        exec "$@" "$python" -u host/sw_usb_exerciser/scripts/bench.py "$phase"
    '''
    run = command(bench, "bash", "-c", setup, "bench", work, bench.get("path", ""), bench["xtc"],
                  bench["python"], phase, *prefix)
    return subprocess.run(run, input=json.dumps(job) if phase == "build" else "", text=True).returncode


def new_work(bench):
    """Make the job directory on the test PC and return its path."""
    return subprocess.check_output(command(bench, "bash", "-c", 'mktemp -d "$HOME"/usb-run.XXXXXXXX'),
                                   text=True).strip()


def main(launch=run_phase, adapters=("host_adapter", "device_adapter"), new_work=new_work):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, add_help=False)
    parser.add_argument("--bench", required=True, help="Name in benches/ or path to a .yml file")
    parser.add_argument("--suite", required=True, choices=sorted(SUITES))
    parser.add_argument("--dry-run", action="store_true", help="Resolve inputs without contacting the bench")
    parser.add_argument("--build-only", action="store_true", help="Build the images without using the boards")
    args = sys.argv[1:]
    split = args.index("--") if "--" in args else len(args)
    args, pytest_args = args[:split], args[split + 1:]
    parser.add_argument("-h", "--help", action="help")
    selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    selector.add_argument("--suite", choices=sorted(SUITES))
    selected, _ = selector.parse_known_args(args)
    if not selected.suite:
        parser.parse_args(args)
    head = git(ROOT, "rev-parse", "HEAD")
    manifest = SUITES[selected.suite].relative_to(ROOT)
    suite = yaml.safe_load(git(ROOT, "show", f"{head}:{manifest}"))
    for repo, default in suite["sources"].items():
        parser.add_argument("--" + repo.replace("_", "-"), default=default, metavar="REF",
                            help=f"{repo} revision (default: {default})")
    options = parser.parse_args(args)
    bench = load_bench(options.bench, adapters)
    sources = {"host/sw_usb_exerciser": head}
    for repo in suite["sources"]:
        ref = getattr(options, repo)
        sources[f"device/{repo}"] = git(ROOT.parent / repo, "rev-parse", "--verify", "--end-of-options",
                                         f"{ref}^{{commit}}")
    if git(ROOT, "status", "--porcelain"):
        print("The exerciser has local changes. The run uses committed HEAD.", file=sys.stderr)
    print(json.dumps(sources, indent=2), flush=True)
    if options.dry_run:
        return 0
    work = new_work(bench)
    print(f"Job on {bench.get('ssh', 'localhost')}: {work}", flush=True)
    stage(bench, work, sources)
    job = dict(bench=bench, suite=options.suite, sources=sources, pytest=pytest_args,
               build_only=options.build_only)
    status = launch(job, work, "build")
    if status or options.build_only:
        return status
    return launch(job, work, "test")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
