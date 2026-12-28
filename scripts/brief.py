#!/usr/bin/env python3
"""Fill in an agent brief: python3 scripts/brief.py <boards|careers|remote|covers> <date> [batch file]"""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
prof = "profile" if (HERE / "profile").is_dir() else "profile.example"
P = json.loads((HERE / prof / "profile.json").read_text())
kind, date = sys.argv[1], sys.argv[2]
text = (HERE / "agents" / f"{kind}.md").read_text()
values = {"DATE": date, "JOBS": str(HERE), "PROFILE": prof, "HOME_CITY": P["home_city"], "NAME": P["name"],
          "PAY_FLOOR": P["pay_floor"], "BATCH": sys.argv[3] if len(sys.argv) > 3 else ""}
values["CANDIDATE"] = (HERE / prof / "candidate.md").read_text().strip().replace("{{PAY_FLOOR}}", P["pay_floor"])
for k, v in values.items():
    text = text.replace("{{" + k + "}}", v)
print(text)
