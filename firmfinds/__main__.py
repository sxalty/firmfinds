"""Terminal entry point.

uv run python -m firmfinds serve      (the web page, at http://127.0.0.1:8000)
"""

import argparse
import sys


def serve_command(args: argparse.Namespace) -> int:
    import uvicorn

    print(f"Open http://127.0.0.1:{args.port} in your browser. Press Ctrl+C to stop.")
    uvicorn.run("firmfinds.web.app:app", host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="firmfinds", description=__doc__)
    commands = parser.add_subparsers(required=True)
    serve = commands.add_parser("serve", help="Run the web page on this computer.")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(handler=serve_command)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
