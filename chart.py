"""Writes the price-history chart: a static HTML page with the data embedded."""

import html
import json
from pathlib import Path

TEMPLATE = (Path(__file__).parent / "chart_template.html").read_text()


def write(path, event, history, generated_at):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "event": {"name": event["name"], "venue": event.get("venue"),
                  "eventDateUtc": event["eventDateUtc"],
                  "marketplaces": [s["marketplace"] for s in event["sources"]]},
        "history": history,
        "generatedAt": generated_at.isoformat(),
    }
    page = (TEMPLATE
            .replace("__TITLE__", html.escape(f"{event['name']} prices"))
            # "</" is escaped so the JSON can't close the <script> tag early
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
    path.write_text(page)
