"""Read-only, loopback-only catalogue for archived USB exerciser runs."""
import argparse
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

SESSION = r"\d{8}-\d{6}-[a-f0-9]{6}"
ASSET = re.compile(rf"/({SESSION})/(index\.html|summary\.json|host\.log|beagle\.tsv\.gz|trace/\d+\.js)")
REPORT = "test-report"  # Optional copy of the xmosdoc HTML output.
HOME = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>USB exerciser · Sessions</title>
<style>
body{margin:0;background:#f2f6fa;color:#142e46;font:15px/1.5 system-ui}
header{background:#112b40;color:white;border-bottom:4px solid #20c6af;padding:28px 6%}
main{margin:22px 6%;overflow:auto}h1{margin:8px 0;font-size:30px}
small{letter-spacing:.12em;color:#8aede1}table{width:100%;background:white;border-collapse:collapse}
input,select{padding:10px;border-radius:7px;border:1px solid #bbcbd6;font:inherit;margin:0 5px 16px 0}
input{width:min(440px,75%)}th,td{text-align:left;border-bottom:1px solid #dce4ec;padding:14px}
th{color:#597083;font-size:13px}a{color:#006a82;font-weight:600}tr:hover{background:#e8f6ff}header a{color:#8aede1}
.PASS{color:#00745e}.FAIL{color:#b52d0e}b{font-size:13px}td:first-child{white-space:nowrap}
</style><header><small>USB EXERCISER / UAC2</small><h1>Test sessions</h1>
Open a session to inspect the stream, timing and individual packets.@REPORT@</header>
<main><input type=search id=q placeholder="Filter by firmware, rate, schedule or omission">
<select id=result aria-label="Result"><option value="">All results</option><option>PASS</option><option>FAIL</option></select>
<span id=n></span><table><thead><tr><th>Report · UTC</th><th>Result</th><th>Schedule / mode</th>
<th>Rates (Hz)</th><th>Device firmware</th><th>Host</th><th>Offline</th></tr></thead><tbody>"""
END = """</tbody></table></main><script>
function filter(){
let count=0;
for(const row of document.querySelectorAll('tbody tr')){
row.hidden=!row.textContent.toLowerCase().includes(q.value.toLowerCase()) ||
           (result.value && row.cells[1].textContent!==result.value);
if(!row.hidden)count++;
}
n.textContent=count+' sessions';
}
q.oninput=result.onchange=filter;filter();
</script></html>"""


def catalogue(root):
    link = f' <a href="/{REPORT}/index.html">Open the regression test report.</a>'
    yield HOME.replace("@REPORT@", link if (root / REPORT / "index.html").is_file() else "")
    for path in sorted(root.glob("*/summary.json"), reverse=True):
        name = path.parent.name
        if not re.fullmatch(SESSION, name) or path.resolve() != path:
            continue
        try:
            s = json.loads(path.read_text())
            result = "PASS" if s["result"] == "PASS" else "FAIL"
            plan = s["schedule"] + (f' · omit {s["skip"]}' if s["skip"] else "")
            if s.get("prime"):
                plan += " · primed"
            if s.get("recovery"):
                plan += " · recovery"
            rates = ", ".join(map(str, s["rates"]))
            yield (f'<tr><td><a href="/{name}/index.html">{escape(s["date"][:19].replace("T", " "))}</a></td>'
                   f'<td><b class="{result}">{result}</b></td><td>{escape(plan)}<br>{escape(s["mode"])}</td>'
                   f'<td>{escape(rates)}</td><td>{escape(s["firmware"])}</td><td>{escape(s["revision"])}</td>'
                   f'<td><a href="/{name}.zip">Save ZIP</a></td></tr>')
        except (OSError, ValueError, KeyError, TypeError):
            continue
    yield END


class Handler(SimpleHTTPRequestHandler):
    def archive(self, folder):
        if folder.resolve() != folder or not folder.is_dir():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{folder.name}.zip"')
        self.end_headers()
        if self.command == "HEAD":
            return
        # Write directly to the connection. The trace files are already compressed.
        with ZipFile(self.wfile, "w") as archive:
            for file in folder.rglob("*"):
                name = file.relative_to(folder.parent).as_posix()
                if ASSET.fullmatch("/" + name) and file.resolve() == file and file.is_file():
                    archive.write(file, name)

    def send_head(self):
        path = urlsplit(self.path).path
        root = Path(self.directory)
        if path == "/":
            data = "".join(catalogue(root)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return BytesIO(data)
        if re.fullmatch(rf"/{SESSION}\.zip", path):
            self.archive(root / path[1:-4])
            return None
        file = root / path[1:]
        permitted = ASSET.fullmatch(path) or path.startswith(f"/{REPORT}/")
        if not permitted or file.resolve() != file or not file.is_file():
            self.send_error(404)
            return None
        return super().send_head()


if __name__ == "__main__":
    from functools import partial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("reports"))
    parser.add_argument("--port", type=int, default=8773)
    args = parser.parse_args()
    handler = partial(Handler, directory=str(args.root.resolve()))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"Serving {args.root} at http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()
