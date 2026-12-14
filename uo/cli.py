"""`uo` command line: one entry point for every tool, so skills can say `uo <group> <cmd>`."""
from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

from uo import __doc__ as DOC, __version__

GROUPS = ["plan", "bench", "proc", "monitor", "experiment", "record", "settings",
          "decision", "quality", "gassist", "serve", "graphics"]


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    ap = argparse.ArgumentParser(prog="uo", description=DOC, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"universal-optimizer {__version__}")
    sub = ap.add_subparsers(dest="group", metavar="<group>")
    for g in GROUPS:
        importlib.import_module(f"uo.{g}").register(sub)
    args = ap.parse_args(argv)
    if (Path(__file__).resolve().parents[1] / "runs" / ".graphics-pending.json").exists():
        print("Temporary graphics change pending. Check 'uo graphics status' and restore after exit.",
              file=sys.stderr)
    if (Path(__file__).resolve().parents[1] / "runs" / ".hd2-pending.json").exists():
        print("Temporary HELLDIVERS 2 change pending. Check 'uo settings status' and restore after exit.",
              file=sys.stderr)
    if not getattr(args, "func", None):
        ap.print_help()
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()
