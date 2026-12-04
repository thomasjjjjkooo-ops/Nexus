import argparse
import json
from pathlib import Path

from nexus_server.main import app


def main() -> None:
    parser = argparse.ArgumentParser(description="Export the Nexus OpenAPI schema.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write UTF-8 LF JSON to this path instead of stdout.",
    )
    args = parser.parse_args()
    payload = json.dumps(app.openapi(), indent=2) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
