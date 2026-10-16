"""ResHub entry point.

    python main.py                      # Qt desktop UI (default)
    python main.py --ui web             # browser UI on http://127.0.0.1:8000
    python main.py --ui web --demo --port 8080
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import webbrowser
from typing import Optional, Sequence

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 8000
BROWSER_DELAY_S = 1.0


def _port(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ResHub resistance acquisition UI")
    parser.add_argument("--ui", choices=("qt", "web"), default="qt",
                        help="interface to start (default: qt)")
    parser.add_argument("--demo", action="store_true", help="run with simulated resistance data")
    web = parser.add_argument_group("web UI only")
    web.add_argument("--host", help=f"bind address (default: {DEFAULT_WEB_HOST})")
    web.add_argument("--port", type=_port, help=f"TCP port (default: {DEFAULT_WEB_PORT})")
    web.add_argument("--allow-remote", action="store_true",
                     help="permit a non-loopback --host (the web UI has no authentication)")
    web.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    return parser


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    web_only = (args.host, args.port, args.allow_remote, args.no_browser)
    if args.ui == "qt":
        if any(web_only):
            parser.error("--host, --port, --allow-remote and --no-browser only apply to --ui web")
        return args
    args.host = args.host or DEFAULT_WEB_HOST
    args.port = args.port or DEFAULT_WEB_PORT
    if args.host not in LOOPBACK_HOSTS and not args.allow_remote:
        parser.error(
            f"refusing to bind {args.host}: the web UI has no authentication and can drive the "
            "instrument. Pass --allow-remote if you really want that."
        )
    return args


def run_qt(args: argparse.Namespace) -> int:
    from PyQt5.QtWidgets import QApplication

    from main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("ResHub")
    window = MainWindow(demo=args.demo)
    window.show()
    logging.getLogger(__name__).info("Application started (ui=qt, demo=%s)", args.demo)
    return app.exec_()


def run_web(args: argparse.Namespace) -> int:
    import uvicorn

    from web_server import ANY_HOST, create_app

    log = logging.getLogger(__name__)
    loopback = args.host in LOOPBACK_HOSTS
    url_host = "localhost" if loopback else args.host
    url = f"http://{url_host}:{args.port}/"
    if not loopback:
        log.warning("Web UI is reachable from the network on %s:%d WITHOUT authentication", args.host, args.port)
    log.info("Application started (ui=web, demo=%s, url=%s)", args.demo, url)
    if not args.no_browser:
        threading.Timer(BROWSER_DELAY_S, webbrowser.open, args=(url,)).start()
    # A remote bind is reached under a name we cannot predict, so the local-host
    # guard is waived there; a loopback bind keeps it.
    allowed_hosts = None if loopback else {ANY_HOST}
    uvicorn.run(create_app(demo=args.demo, allowed_hosts=allowed_hosts),
                host=args.host, port=args.port, log_config=None)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    from logging_config import setup_logging

    setup_logging()
    return run_qt(args) if args.ui == "qt" else run_web(args)


if __name__ == "__main__":
    raise SystemExit(main())
