"""Run the reproducible acceptance suite on a disposable installed release."""

import argparse
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".build-work/acceptance"))
    parser.add_argument("--browser-channel")
    parser.add_argument("--skip-browser", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    commands = [
        ("final_project.verify", "--output", str(args.output / "integration.txt")),
        ("final_project.scale", "--output", str(args.output / "scaled-plans.json")),
    ]
    if not args.skip_browser:
        browser = ["final_project.browser_verify", "--artifacts", str(args.output / "browser")]
        if args.browser_channel:
            browser += ["--channel", args.browser_channel]
        commands.append(browser)
    for command in commands:
        subprocess.run([sys.executable, "-m", *command], check=True)


if __name__ == "__main__":
    main()
