"""Export an on-demand preview after verification. No GitHub publication or raw analytics."""
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from check_weekly import validate_report


def build(home, success):
    now = datetime.now(ZoneInfo("Europe/Bucharest")).strftime("%d.%m.%Y %H:%M")
    result = {"id": uuid.uuid4().hex, "status": f"{now} · Analiza nu a trecut toate verificările. "
              "Nu am publicat nimic. Este posibil să fie deja în curs o rulare."}
    if success:
        snapshot = json.loads((home / "data/weekly_snapshot.json").read_text())
        day = snapshot["date"]
        report = (home / "site/reports" / f"weekly-{day}.md").read_text()
        facts = json.loads((home / "data/pensiune_facts.json").read_text())
        validate_report(report, facts)
        terms = snapshot["trends"].get("timeline_terms", {})
        labels = {"ok": "OK", "partial": "date parțiale", "not_configured": "fără acces"}
        status = " · ".join(f"{title} {labels.get(snapshot[key]['status'], 'fără date')}"
                            for key, title in [("news", "Știri"), ("gsc", "Search Console"), ("ga4", "GA4")])
        result.update(status=f"{now} · Analiză verificată. Fără publicare.\n"
                      f"Trends · {terms.get('daily', 0)} serii zilnice, {terms.get('weekly', 0)} săptămânale.\n"
                      f"{status}\nRaportul complet este la /rezultat.",
                      proposal=re.split(r"^## .+$", report, flags=re.M)[2].strip(), report=report)
    return result


if __name__ == "__main__":
    home = Path.home()
    result = build(home, os.getenv("SERVICE_RESULT") == "success")
    target = home / "delivery" / "analysis.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False))
    tmp.chmod(0o644)
    tmp.replace(target)
