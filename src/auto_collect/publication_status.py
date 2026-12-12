"""Shared date, freshness and edition markup for the dashboard and timeline."""
from datetime import datetime
from pathlib import Path


EDITION_LABELS = {"basic": "基本版", "extended": "拡張版"}


def with_publication_status(template: str, latest_path: str, generated: datetime, edition: str | None) -> str:
    status = Path(__file__).with_name("publication_status.html").read_text(encoding="utf-8").strip()
    # Historical and editorial editions have no automatic edition identifier.
    meta = label = ""
    if edition is not None:
        if edition not in EDITION_LABELS:
            raise ValueError("Unknown daily publication edition")
        meta = f'<meta name="report:edition" content="{edition}">'
        label = f'<strong id="report-edition">{EDITION_LABELS[edition]}</strong>'
    return (template.replace("{{PUBLICATION_STATUS}}", status)
            .replace("{{EDITION_META}}", meta)
            .replace("{{EDITION_LABEL}}", label)
            .replace("{{LATEST_PATH}}", latest_path)
            .replace("{{GENERATED_ISO}}", generated.isoformat())
            .replace("{{GENERATED_AT}}", generated.strftime("%Y-%m-%d %H:%M")))
