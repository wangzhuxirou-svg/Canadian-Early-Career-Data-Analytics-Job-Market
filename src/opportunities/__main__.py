import argparse
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Instagram opportunity tools.")
    commands = (
        "ocr", "extract", "review", "run", "schedule", "report",
        "recover-lock", "recover-interrupted", "triage", "cleanup",
    )
    parser.add_argument("command", choices=commands)
    if len(sys.argv) < 2 or sys.argv[1] in {"-h", "--help"}:
        parser.parse_args()
    arguments = parser.parse_args([sys.argv[1]])

    if arguments.command == "triage":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from src.opportunities.triage import main as command
    elif arguments.command == "cleanup":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from src.opportunities.cleanup import main as command
    elif arguments.command == "ocr":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from src.opportunities.ocr import main as command
    elif arguments.command == "extract":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from src.opportunities.extract import main as command
    elif arguments.command == "review":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from src.opportunities.review import main as command
    elif arguments.command in {"run", "schedule", "report", "recover-lock", "recover-interrupted"}:
        from src.opportunities.cli import main as command
    else:
        parser.error(f"Unsupported command: {arguments.command}")
    raise SystemExit(command())


if __name__ == "__main__":
    main()
