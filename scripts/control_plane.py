"""Serve the disposable console on the IPv4 loopback interface."""

import argparse
import logging

import uvicorn

from agentshield_lab.platform.demo_console import demo_app


def main():
    logging.getLogger("presidio-analyzer").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--demo", action="store_true", help="Run the default synthetic console")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535")
    with demo_app() as app:
        print(f"AgentShield  http://127.0.0.1:{args.port}/#platform", flush=True)
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=args.port,
            log_level="warning",
            proxy_headers=False,
            access_log=False,
        )


if __name__ == "__main__":
    main()
