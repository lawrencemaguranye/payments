import json
import sys
from pathlib import Path

import typer

from postilion_agent.config import get_settings

app = typer.Typer(help="AI troubleshooting agent for Postilion payment-switch environments.")


@app.command()
def doctor() -> None:
    """Check that the environment is configured correctly."""
    settings = get_settings()

    def count_files(path: Path) -> int:
        return sum(1 for p in path.rglob("*") if p.is_file() and p.name != ".gitkeep")

    checks = [
        ("ANTHROPIC_API_KEY", "set" if settings.anthropic_api_key else "MISSING - add it to .env"),
        ("Reasoning model", settings.anthropic_model),
        ("Embedding model", settings.embedding_model),
        ("docs/", f"{count_files(settings.docs_dir)} file(s)" if settings.docs_dir.exists() else "MISSING"),
        ("runbooks/", f"{count_files(settings.runbooks_dir)} file(s)" if settings.runbooks_dir.exists() else "MISSING"),
        ("index/", "built" if count_files(settings.index_dir) else "not built yet (run `payments index`)"),
    ]

    width = max(len(label) for label, _ in checks)
    for label, value in checks:
        typer.echo(f"{label.ljust(width)}  {value}")


@app.command()
def index() -> None:
    """Build or incrementally update the local vector index from docs/ and runbooks/."""
    from postilion_agent.ingest.indexer import build_index

    typer.echo("Indexing corpus...")
    report = build_index()

    typer.echo(f"Added:     {len(report.added)}")
    typer.echo(f"Updated:   {len(report.updated)}")
    typer.echo(f"Removed:   {len(report.removed)}")
    typer.echo(f"Unchanged: {report.unchanged}")
    if report.skipped:
        typer.echo(f"Skipped:   {len(report.skipped)}")
        for path, reason in report.skipped:
            typer.echo(f"  - {path}: {reason}")


@app.command()
def trace(
    path: Path | None = typer.Argument(None, help="Trace file to read. Omit (or pass -) to read stdin."),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON instead of a readable summary."),
    show_unset: bool = typer.Option(False, "--show-unset", help="Include fields the trace logged as <not set>."),
) -> None:
    """Decode a Postilion ATM device-message trace into annotated fields."""
    from postilion_agent.trace import format_message, message_to_dict, parse_trace

    text = sys.stdin.read() if path is None or str(path) == "-" else path.read_text()
    messages = parse_trace(text)
    if not messages:
        typer.echo("No message blocks found - expected a line like '[<time>] - Message to [...]'.", err=True)
        raise typer.Exit(code=1)

    if as_json:
        typer.echo(json.dumps([message_to_dict(m) for m in messages], indent=2))
        return

    for index, message in enumerate(messages):
        if index:
            typer.echo("")
        typer.echo(format_message(message, show_unset=show_unset))


if __name__ == "__main__":
    app()
