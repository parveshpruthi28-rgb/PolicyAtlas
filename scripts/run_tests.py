"""Run the suite against TEST_DATABASE_URL or an optional temporary pgserver."""

import argparse
import os
import tempfile
from pathlib import Path

import pytest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-pdf", type=Path)
    parser.add_argument("--commission-pdf", type=Path)
    args, pytest_args = parser.parse_known_args()
    if args.sample_pdf:
        os.environ["SAMPLE_PDF"] = str(args.sample_pdf.resolve())
    if args.commission_pdf:
        os.environ["COMMISSION_SAMPLE_PDF"] = str(args.commission_pdf.resolve())
    if os.environ.get("TEST_DATABASE_URL"):
        return pytest.main(pytest_args or ["-q"])
    try:
        import pgserver
    except ImportError:
        parser.error(
            "Set TEST_DATABASE_URL to a local PostgreSQL database, or install optional pgserver"
        )
    with tempfile.TemporaryDirectory(prefix="policyatlas-postgres-") as directory:
        server = pgserver.get_server(Path(directory) / "db")
        try:
            os.environ["TEST_DATABASE_URL"] = server.get_uri().replace(
                "postgresql://", "postgresql+psycopg://", 1
            )
            print("Running integration tests against an isolated temporary PostgreSQL instance.")
            return pytest.main(pytest_args or ["-q"])
        finally:
            server.cleanup()
            os.environ.pop("TEST_DATABASE_URL", None)


if __name__ == "__main__":
    raise SystemExit(main())
