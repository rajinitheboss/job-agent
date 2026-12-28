#!/usr/bin/env python3
"""
Cover letters for the job list.

The letters themselves are written by the cover-letter agent (agents/covers.md) into covers/<id>.txt,
one per posting, using only the facts in profile/facts.md. This script:
  --plan N   lists postings in jobs.json that have no letter yet and splits them into N batch files
             (covers/todo-*.json) for the agent runs
  (default)  attaches each letter to jobs.json, checks it for claims the resume doesn't support,
             and renders a one-page PDF next to the resumes (cover_letters/NN_Company_Role.pdf)
tailor.py calls attach() too, so a rebuild keeps the letters.
"""
import datetime, hashlib, html, json, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
COVERS = HERE / "covers"
PDFS = HERE / "cover_letters"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE = HERE / "profile" if (HERE / "profile").is_dir() else HERE / "profile.example"
P = json.loads((PROFILE / "profile.json").read_text())

def cover_id(url): return hashlib.sha1(url.encode()).hexdigest()[:12]
def cover_file(j): return COVERS / f"{cover_id(j['url'])}.txt"

# ---------- checks: flag anything the resume can't back up, so you read that letter before sending ----------
NEVER = {  # skills not on the resume (edit for yours); mentioning them is OK only as "keen to ramp up on", so flag for a read
    "Lambda": r"\blambda\b", "Python": r"\bpython\b", "Go": r"\bgolang\b|\bgo\b(?= (code|services|developer|engineer|language|microservices)|,| and )",
    "Kubernetes": r"kubernetes|\bk8s\b", "Terraform": r"terraform", "Rust": r"\brust\b", "Scala": r"\bscala\b",
    "C#/.NET": r"c#|\.net\b", "GCP": r"\bgcp\b|google cloud", "Azure": r"\bazure\b", "Ruby": r"\bruby\b",
}
HONEST = r"rather than|central to (this|the) role|be direct|\bteam (in|that|on)\b|\bnot\b|professionally|carry (it|that) over|(keen|eager|excited|happy|ready|look(ing)? forward) to (learn|ramp|pick|grow|work|get)|ramp(ing)? up|haven't|have not|not yet|new to|day-to-day languages"
OK_NUMBERS = set(P.get("ok_numbers", [])) | set(re.findall(r"\d+(?:\.\d+)?", P["phone"] + " " + P["linkedin"]))
BAD_PHRASES = [r"\bpassionat", r"rock ?star", r"synerg", r"\bled a team\b", r"\bmentor", r"notice period", r"\bsalary\b", r"\bctc\b"]

def check(text, j):
    issues, low = [], text.lower()
    scan = low.replace((j.get("title") or "").lower(), "the role")  # the job title may name a skill (e.g. "Backend (Golang)")
    scan = scan.replace((j.get("company") or "").lower(), "the company")
    scan = re.sub(r"\b[a-z]+\d+\w*|\b\d+[a-z]+\w*|\b24/7\b", "", scan).replace(".net", "dotnet").replace("b.tech", "btech")  # names like M365, 3P, 8th
    for name, pat in NEVER.items():
        for m in re.finditer(pat, scan):
            sent = scan[max(0, scan.rfind(".", 0, m.start()) + 1): (scan.find(".", m.end()) + 1) or len(scan)]
            if not re.search(HONEST + r"|the posting|posting (asks|wants|mentions|centres)|role asks|asks for|looking for", sent):
                issues.append(f"mentions {name} (not on your resume): check the wording"); break
    nums = set(re.findall(r"\d+(?:\.\d+)?", scan)) - OK_NUMBERS
    if nums: issues.append("numbers not on your resume: " + ", ".join(sorted(nums)))
    for p in BAD_PHRASES:
        if re.search(p, low): issues.append(f"phrase to check: “{re.search(p, low).group(0)}”")
    for c in P.get("checks", []):  # your own "never say this" patterns, e.g. two projects that must not be mixed up
        if re.search(c["pattern"], low): issues.append(c["message"])
    words = len(text.split())
    if words < 150 or words > 380: issues.append(f"length {words} words (aim 220–320)")
    words_c = re.findall(r"[a-z0-9]+", (j.get("company") or "").lower())
    initials = "".join(w[0] for w in words_c) if len(words_c) > 1 else ""
    if words_c and words_c[0] not in low and not (initials and re.search(rf"\b{initials}\b", low)):
        issues.append("doesn't name the company")
    return issues

# ---------- PDF ----------
def letter_html(j, text):
    e = html.escape
    paras = "".join(f"<p>{e(p).replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", text.strip()))
    date = datetime.date.today().strftime("%d %B %Y").lstrip("0")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Cover letter</title><style>
@page {{ size: A4; margin: 0; }}
body {{ font-family: Charter, "Bitstream Charter", Georgia, serif; color: #1a1a1a; font-size: 11pt; line-height: 1.5; width: 210mm; margin: 0; }}
.page {{ padding: 20mm 22mm; }}
h1 {{ font-size: 20pt; margin: 0; letter-spacing: .2px; }}
.contact {{ color: #444; font-size: 9.5pt; margin-top: 3px; border-bottom: 1px solid #c9ccd3; padding-bottom: 10px; }}
.meta {{ margin: 16px 0 14px; font-size: 10pt; color: #333; }}
p {{ margin: 0 0 10px; }}
</style></head><body><div class="page">
<h1>{e(P['name'])}</h1>
<div class="contact">{e(P['letter_headline'])} · {e(P['email'])} · {e(P['phone'])} · {e(P['linkedin'])}</div>
<div class="meta">{e(date)}<br><b>Re: {e(j.get('title') or '')}, {e(j.get('company') or '')}</b>{(' (' + e(j['location']) + ')') if j.get('location') else ''}</div>
{paras}
</div></body></html>"""

def render(j, text, out_pdf):
    tmp = out_pdf.with_suffix(".html")
    tmp.write_text(letter_html(j, text))
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={out_pdf}", tmp.resolve().as_uri()],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    tmp.unlink()
    return len(re.findall(rb"/Type\s*/Page[^s]", out_pdf.read_bytes())) if out_pdf.exists() else 0

def attach(jobs):
    """Add cover_letter, cover_check and cover_pdf to each job that has a letter. Returns (with, missing)."""
    PDFS.mkdir(exist_ok=True)
    for old in PDFS.glob("*.pdf"): old.unlink()
    have = 0
    for j in jobs:
        for k in ("cover_letter", "cover_check", "cover_pdf"): j.pop(k, None)
        f = cover_file(j) if j.get("url") else None
        if not (f and f.exists() and f.read_text().strip()): continue
        text = f.read_text().strip()
        issues = check(text, j)
        name = Path(j["resume"]).name if j.get("resume") else f"{cover_id(j['url'])}.pdf"
        pages = render(j, text, PDFS / name)
        if pages != 1: issues.append(f"PDF is {pages} pages")
        j["cover_letter"], j["cover_check"], j["cover_pdf"] = text, issues, f"cover_letters/{name}"
        have += 1
    return have, len(jobs) - have

def plan(n):
    jobs = json.loads((HERE / "jobs.json").read_text())
    COVERS.mkdir(exist_ok=True)
    for old in COVERS.glob("todo-*.json"): old.unlink()
    todo = [{"file": str(cover_file(j)), "company": j.get("company"), "title": j.get("title"), "location": j.get("location"),
             "work_mode": j.get("work_mode"), "url": j.get("url"), "skills_required": j.get("skills_required"),
             "skills_preferred": j.get("skills_preferred"), "matched": j["fit"]["matched"], "gaps": j["fit"]["gaps"],
             "recruiter_name": j.get("recruiter_name", ""), "notes": j.get("notes", "")}
            for j in jobs if j.get("url") and not cover_file(j).exists()]
    n = max(1, min(n, len(todo))) if todo else 0
    for i in range(n):
        (COVERS / f"todo-{i + 1}.json").write_text(json.dumps(todo[i::n], indent=1, ensure_ascii=False))
    print(f"{len(todo)} letters to write in {n} batches")

def main():
    if "--plan" in sys.argv:
        plan(int(sys.argv[sys.argv.index("--plan") + 1])); return
    jobs = json.loads((HERE / "jobs.json").read_text())
    have, missing = attach(jobs)
    (HERE / "jobs.json").write_text(json.dumps(jobs, indent=2, ensure_ascii=False))
    import tailor  # refresh index.html so it links the letters
    dropped = json.loads((HERE / "dropped.json").read_text()) if (HERE / "dropped.json").exists() else []
    tailor.write_report(jobs, dropped)
    flagged = [(j["id"], j["company"], j["cover_check"]) for j in jobs if j.get("cover_check")]
    print(f"cover letters: {have} attached, {missing} missing, {len(flagged)} flagged for a read")
    for f in flagged: print("  ", *f)

if __name__ == "__main__":
    main()
