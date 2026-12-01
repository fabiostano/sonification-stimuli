"""Process new stimulus files, then open the local Stimulus Explorer."""

import argparse
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import subprocess
import sys
import webbrowser


PROJECT = Path(__file__).resolve().parents[2]
SITE_DIST = PROJECT / "sites" / "stimulus-explorer" / "dist"
STIMULI = PROJECT / "stimuli"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--force", action="store_true", help="Reprocess files even when the cached job is complete")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    def process(*options):
        command = [sys.executable, "-m", "sonification_stimuli.endpoints", *options, "--save-mp3s"]
        if args.force:
            command.append("--force")
        subprocess.run(command, cwd=PROJECT, check=True)

    for algorithm in ("classic", "resonant"):
        process("--drone", "--drone-algorithm", algorithm)
    process("--stimuli-folder", str(STIMULI))
    subprocess.run(
        [sys.executable, str(SITE_DIST.parent / "scripts" / "prepare_sources.py"),
         "--stimuli-folder", str(STIMULI)],
        cwd=PROJECT,
        check=True,
    )

    handler = lambda *values, **options: SimpleHTTPRequestHandler(
        *values, directory=str(SITE_DIST), **options)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Stimulus Explorer: {url}")
    print("Both drones and new or changed files in stimuli/ were processed; complete cached jobs were skipped.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
