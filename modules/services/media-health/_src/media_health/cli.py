"""`media-health <command> ...` - subcommands register themselves with @command."""

import argparse
import sys

COMMANDS = {}


def command(name, help_text):
    """Register fn(args) under `name`; fn.configure(parser) may add arguments."""
    def wrap(fn):
        COMMANDS[name] = (fn, help_text)
        return fn
    return wrap


def main(argv=None):
    from . import _commands  # noqa: F401  (imports every module that registers a command)
    ap = argparse.ArgumentParser(prog="media-health")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, (fn, help_text) in sorted(COMMANDS.items()):
        p = sub.add_parser(name, help=help_text)
        getattr(fn, "configure", lambda _p: None)(p)
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    return COMMANDS[args.cmd][0](args) or 0
