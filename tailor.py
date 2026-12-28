#!/usr/bin/env python3
"""
Job list + tailored resumes.

Reads the search results in raw/*.json, filters and de-duplicates them, and for each posting:
  - matches the posting's skills against what is TRUE on the resume (SKILLS below, have=True)
  - lists skills the posting asks for that are NOT on the resume as "gaps" (never added to the resume)
  - writes a tailored one-page resume PDF: same experience bullets, with the summary and skills
    re-ordered and phrased in the posting's own keywords
  - drafts (never sends) an email when the company published a contact address
Outputs: jobs.json, jobs.csv, index.html (open in a browser), resumes/*.pdf, emails/*.txt

Run:  python3 tailor.py                 (rebuild from raw/)
      python3 tailor.py --search-run    (used by scripts/run.sh after a new search: marks today's finds as "new")
"""
import csv, datetime, html, json, re, subprocess, sys, unicodedata, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
PROFILE = HERE / "profile" if (HERE / "profile").is_dir() else HERE / "profile.example"   # your details; git ignores profile/
P = json.loads((PROFILE / "profile.json").read_text())
RESUME_SRC = PROFILE / "resume.html"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SEEN = HERE / "seen.json"          # when each posting was first found, and the dates of search runs
MAX_AGE_DAYS = 60                  # a posting first found more than this long ago is treated as probably filled
TODAY = datetime.date.today().isoformat()
HOME = P["home_city"].lower()

# ---------------------------------------------------------------------------------------------
# What is on the resume lives in profile/skills.json. have=true means it's true and may be used as a keyword.
# have=false means "the posting asks for it, you haven't confirmed it": reported as a gap only.
# ---------------------------------------------------------------------------------------------
_S = json.loads((PROFILE / "skills.json").read_text())
SKILLS = [(s["group"], s["label"], s["patterns"], s["have"]) for s in _S["skills"]]
GROUP_ORDER, GROUP_TITLES, GENERIC = _S["group_order"], _S["group_titles"], set(_S["generic"])
COMPILED = [(g, lab, [re.compile(p, re.I) for p in pats], have) for g, lab, pats, have in SKILLS]

# Phrases that never count as gaps or matches (degrees, soft skills, etc.)
def detect(text):
    return [(g, lab, have) for g, lab, pats, have in COMPILED if any(p.search(text) for p in pats)]

def analyse(job):
    req, pref = job.get("skills_required") or [], job.get("skills_preferred") or []
    matched, gaps, order = [], [], []
    for weight, items in ((2, req), (1, pref)):
        for phrase in items:
            found = detect(phrase)
            # "Java, Go or Python" lists alternatives: if you have one of them, the others aren't gaps
            is_list = bool(re.search(r",|\bor\b|/", phrase))
            have_any = any(h for _, _, h in found)
            for g, lab, have in found:
                if have:
                    if lab not in matched: matched.append(lab); order.append((weight, lab))
                elif lab not in gaps and not (is_list and have_any):
                    gaps.append(lab)
    # also scan the title (e.g. "Backend", "Full Stack")
    for g, lab, have in detect(job.get("title", "")):
        if have and lab not in matched: matched.append(lab); order.append((1, lab))
    order.sort(key=lambda x: -x[0])
    denom = len(matched) + len(gaps)
    return {"matched": [lab for _, lab in order], "gaps": gaps, "match_pct": round(100 * len(matched) / denom) if denom else None}

# ---------------------------------------------------------------------------------------------
def load_jobs():
    jobs = []
    for f in sorted((HERE / "raw").glob("*.json")):
        try:
            data = json.loads(f.read_text())
        except Exception as e:
            print(f"! could not read {f.name}: {e}", file=sys.stderr); continue
        for j in data if isinstance(data, list) else []:
            j["_file"] = f.stem
            # "yes" means the posting itself states pay at or above the floor; an estimate (levels.fyi etc.) is only "likely"
            if j.get("pay_meets_floor") == "yes" and not (j.get("pay_stated") or "").strip():
                j["pay_meets_floor"] = "likely"
            jobs.append(j)
    return jobs

def norm(s): return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()

def keep(j):
    why = []
    if j.get("eligible") not in ("yes", "unclear"): why.append("you can't work there (location or work permit)")
    if j.get("pay_meets_floor") == "no": why.append(f"pay below {P['pay_floor']}")
    if j.get("level") == "SDE-1" and j.get("pay_meets_floor") not in ("yes", "likely"): why.append(f"junior role without evidence of {P['pay_floor']}+")
    my = j.get("min_years")
    if isinstance(my, (int, float)) and my > 4: why.append(f"needs {my}+ years")
    if not j.get("url"): why.append("no link")
    fs = j.get("first_seen")
    if fs and (datetime.date.fromisoformat(TODAY) - datetime.date.fromisoformat(fs)).days > MAX_AGE_DAYS:
        why.append(f"first found {fs}, over {MAX_AGE_DAYS} days ago: probably filled")
    return why

def job_ids(j):
    """Long numeric or hex IDs in the posting/apply links (same ID = same posting)."""
    ids = set()
    for u in (j.get("url"), j.get("apply_url")):
        ids |= set(re.findall(r"(?<![0-9a-f])(\d{6,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![0-9a-f])", (u or "").lower()))
    return {(norm(j.get("company")).split(" ")[0], i) for i in ids}

def dedupe(jobs):
    seen, by_id, out = {}, {}, []
    for j in jobs:
        city = norm(j.get("location")).split(" ")[0] if j.get("location") else ""
        key = (norm(j.get("company")), norm(j.get("title")), city)
        hit = seen.get(key) or next((by_id[i] for i in job_ids(j) if i in by_id), None)
        if hit is not None:
            o = hit
            for k, v in j.items():  # fill blanks from the duplicate
                if not o.get(k) and v: o[k] = v
            continue
        seen[key] = j; out.append(j)
        for i in job_ids(j): by_id[i] = j
    return out

CLOSED_TEXT = re.compile(r"no longer accepting applications|job is no longer available|this job (has expired|is closed|is no longer)|position has been filled|job (posting )?(has been )?closed|no longer open", re.I)
CURL = next((c for c in ("/opt/homebrew/opt/curl/bin/curl", "/opt/homebrew/bin/curl", "/usr/local/opt/curl/bin/curl") if Path(c).exists()), "/usr/bin/curl")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

def link_status(url):
    """HTTP status, or "closed" when the page loads but says the job is no longer open."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"}, method="GET")
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read(3_000_000).decode("utf-8", "ignore")
            return "closed" if CLOSED_TEXT.search(body) else str(r.status)
    except urllib.error.HTTPError as e:
        return str(e.code)
    except Exception:  # e.g. sites whose TLS setup the system Python can't talk to: try the Mac's curl
        try:
            r = subprocess.run([CURL, "-sL", "-m", "25", "-A", UA, "-w", "\n%{http_code}", url], capture_output=True, timeout=40)
            body, _, code = r.stdout.decode("utf-8", "ignore").rpartition("\n")
            if not code.strip().isdigit() or code.strip() == "000": return "unreachable"
            return "closed" if CLOSED_TEXT.search(body) else code.strip()
        except Exception:
            return "unreachable"

def rank(j):
    pay = {"yes": 3, "likely": 2, "unknown": 1}.get(j.get("pay_meets_floor"), 0)
    elig = 2 if j.get("eligible") == "yes" else 0
    home = 1 if HOME in (j.get("location") or "").lower() else 0
    return -(elig * 100 + pay * 30 + (j["fit"]["match_pct"] or 0) * 0.5 + home * 15)

def slug(s, n=40):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:n] or "x"

# ---------------------------------------------------------------------------------------------
def tailored_summary(j, fit, n_top=7):
    t = (j.get("title") or "").lower()
    focus = "full-stack and backend systems" if re.search(r"full[- ]?stack", t) else \
            "reliable cloud and backend systems" if re.search(r"sre|reliab|infra|platform|cloud|devops", t) else \
            "scalable backend services and distributed systems"
    top = [m for m in fit["matched"] if m not in GENERIC][:n_top]
    skills = (" Skilled in " + ", ".join(top) + ".") if top else ""
    return P["summary_lead"].format(focus=focus) + P["summary_tail"] + skills

def tailored_skills(fit):
    """One row per group, every true skill kept; the ones this posting asks for come first."""
    matched = set(fit["matched"])
    rows = []
    for g in GROUP_ORDER:
        labs = [lab for gg, lab, _, have in SKILLS if gg == g and have and lab not in ("Cloud platforms", "Backend development")]
        labs.sort(key=lambda l: (l not in matched, fit["matched"].index(l) if l in matched else 0))
        rows.append(f"    <li><b>{GROUP_TITLES[g]}:</b> " + ", ".join(html.escape(l) for l in labs) + "</li>")
    return '  <ul class="skills">\n' + "\n".join(rows) + "\n  </ul>"

def build_resume(j, fit, out_pdf):
    """Render the tailored resume; if it runs past one page, shorten the summary and step the font down slightly."""
    src = RESUME_SRC.read_text()
    pages = 0
    for n_top, font in ((7, 9.9), (6, 9.7), (5, 9.5), (4, 9.3), (3, 9.1)):
        s = re.sub(r'<p class="summary">.*?</p>', '<p class="summary">' + html.escape(tailored_summary(j, fit, n_top)) + "</p>", src, count=1, flags=re.S)
        s = re.sub(r'  <ul class="skills">.*?</ul>', tailored_skills(fit), s, count=1, flags=re.S)
        s = s.replace("font-size: 9.9pt;", f"font-size: {font}pt;", 1)
        tmp = out_pdf.with_suffix(".html")
        tmp.write_text(s)
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={out_pdf}", tmp.resolve().as_uri()],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        tmp.unlink()
        pages = len(re.findall(rb"/Type\s*/Page[^s]", out_pdf.read_bytes())) if out_pdf.exists() else 0
        if pages == 1: break
    return pages

def cover_note(j, fit):
    """Short note for a cover-letter box, a referral request or an email. Only facts from profile.json."""
    first = (j.get("recruiter_name") or "").split(" ")[0] or "Hiring team"
    top = ", ".join([m for m in fit["matched"] if m not in GENERIC][:4])
    return f"""Hi {first},

{P["note_intro"].format(title=j["title"])}

{P["note_body"].format(top=top)}

My resume is attached. I'd be glad to talk whenever suits you.

Thanks,
{P["name"]}
{P["email"]} · {P["phone"]}
"""

def email_draft(j, fit, pdf_name):
    return f"""To: {j['contact_email']}
Subject: Application: {j['title']} ({j.get('location','')}) – {P['name']}
Attach: resumes/{pdf_name}
Posting: {j['url']}

""" + cover_note(j, fit)

def referral_links(j):
    """LinkedIn people searches for a referral: people at the company from your school or past employers (profile.json referral_orgs)."""
    c = (j.get("company") or "").strip()
    q = lambda k: "https://www.linkedin.com/search/results/people/?keywords=" + urllib.parse.quote(k)
    return [{"label": f"{o} people there", "url": q(f'"{c}" "{o}"')} for o in P.get("referral_orgs", [])]

def load_seen():
    try: d = json.loads(SEEN.read_text())
    except Exception: d = {}
    d.setdefault("runs", []); d.setdefault("first_seen", {})
    return d

# ---------------------------------------------------------------------------------------------
def main():
    seen = load_seen()
    if "--search-run" in sys.argv and TODAY not in seen["runs"]:
        seen["runs"].append(TODAY)
    raw = load_jobs()
    # every URL ever found, so the next search can skip postings it already has
    (HERE / "known_urls.txt").write_text("\n".join(sorted({u for j in raw for u in (j.get("url"), j.get("apply_url")) if u})) + "\n")
    kept, dropped = [], []
    for j in dedupe(raw):
        if j.get("url"):
            j["first_seen"] = seen["first_seen"].setdefault(j["url"], (j.get("checked") or TODAY)[:10])
        why = keep(j)
        (dropped if why else kept).append((j, why))
    if not seen["runs"]:  # first run of the new scheme: the existing finds count as the latest search
        seen["runs"].append(max([j.get("first_seen", TODAY) for j, _ in kept] or [TODAY]))
    last_run = seen["runs"][-1]
    jobs = []
    for j, _ in kept:
        j["link_check"] = link_status(j["url"])
        if j["link_check"] in ("404", "410", "closed"):
            dropped.append((j, ["posting closed (the page says it's no longer accepting applications)" if j["link_check"] == "closed"
                                else f"posting closed (link returned {j['link_check']})"])); continue
        j["fit"] = analyse(j)
        j["new_this_run"] = j["first_seen"] >= last_run
        j["referrals"] = referral_links(j)
        jobs.append(j)
    jobs.sort(key=lambda j: (not j["new_this_run"], rank(j)))
    (HERE / "resumes").mkdir(exist_ok=True); (HERE / "emails").mkdir(exist_ok=True)
    for old in list((HERE / "resumes").glob("*.pdf")) + list((HERE / "emails").glob("*.txt")):
        old.unlink()
    over = []
    for i, j in enumerate(jobs, 1):
        j["id"] = i
        name = f"{i:02d}_{slug(j.get('company'), 24)}_{slug(j.get('title'), 40)}.pdf"
        pages = build_resume(j, j["fit"], HERE / "resumes" / name)
        j["resume"] = f"resumes/{name}"
        if pages != 1: over.append((name, pages))
        j["cover_note"] = cover_note(j, j["fit"])
        if j.get("contact_email"):
            (HERE / "emails" / name.replace(".pdf", ".txt")).write_text(email_draft(j, j["fit"], name))
            j["email_draft"] = "emails/" + name.replace(".pdf", ".txt")
        print(f"{i:02d}{' NEW' if j['new_this_run'] else ''}  {j.get('company')} | {j.get('title')} | match {j['fit']['match_pct']}% | link {j['link_check']}")
    import covers
    n_cov, n_missing = covers.attach(jobs)
    print(f"cover letters: {n_cov} attached, {n_missing} still to write")
    (HERE / "jobs.json").write_text(json.dumps(jobs, indent=2, ensure_ascii=False))
    with open(HERE / "jobs.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["#", "New", "First found", "Company", "Role", "Level", "Location", "Mode", "Eligible", f"Pay ≥ {P['pay_floor']}", "Pay", "Posted", "Min years",
                    "Match %", "Gaps", "Posting", "Apply", "Contact email", "Recruiter", "Resume", "Cover letter", "Link check", "Source", "Warning", "Notes"])
        for j in jobs:
            w.writerow([j["id"], "yes" if j["new_this_run"] else "", j.get("first_seen"), j.get("company"), j.get("title"), j.get("level"), j.get("location"), j.get("work_mode"), j.get("eligible"),
                        j.get("pay_meets_floor"), j.get("pay_stated") or j.get("pay_estimate"), j.get("posted"), j.get("min_years"),
                        j["fit"]["match_pct"], "; ".join(j["fit"]["gaps"]), j.get("url"), j.get("apply_url"), j.get("contact_email"),
                        j.get("recruiter_name"), j["resume"], j.get("cover_pdf", ""), j["link_check"], j.get("source"), j.get("warning", ""), j.get("notes", "")])
    (HERE / "dropped.json").write_text(json.dumps([{"company": j.get("company"), "title": j.get("title"), "url": j.get("url"), "why": why} for j, why in dropped], indent=2, ensure_ascii=False))
    write_report(jobs, dropped)
    SEEN.write_text(json.dumps(seen, indent=1, sort_keys=True))
    new = [j for j in jobs if j["new_this_run"]]
    (HERE / "latest_run.json").write_text(json.dumps({
        "date": TODAY, "search_run": last_run, "kept": len(jobs), "new": len(new),
        "new_home_city": sum(HOME in (j.get("location") or "").lower() for j in new),
        "new_remote": sum(j.get("work_mode") == "remote" for j in new),
        "closed_or_stale": sum(1 for _, w in dropped if any(("closed" in x or "probably filled" in x) for x in w)),
        "resumes_over_one_page": [n for n, _ in over],
        "top_new": [f"{j.get('company')}: {j.get('title')} ({j.get('location')})" for j in new[:5]]}, indent=1, ensure_ascii=False))
    print(f"\nnew this run: {len(new)}")
    print(f"\nkept {len(jobs)}, dropped {len(dropped)}, resumes over one page: {over or 'none'}")

def write_report(jobs, dropped):
    def e(x): return html.escape(str(x or ""))
    from collections import Counter
    gapc = Counter(g for j in jobs for g in j["fit"]["gaps"])
    rows = []
    for j in jobs:
        pay = j.get("pay_stated") or j.get("pay_estimate") or "not stated"
        paysrc = f' <a href="{e(j.get("pay_estimate_source"))}">source</a>' if j.get("pay_estimate_source") else ""
        contact = (f'<a href="mailto:{e(j["contact_email"])}">{e(j["contact_email"])}</a><br><a href="{e(j.get("email_draft"))}">email draft</a>'
                   if j.get("contact_email") else (e(j.get("recruiter_name")) or "—"))
        lc = j["link_check"]
        live = "" if lc == "200" else (f'<br><span class="warn">⚠ link returned {e(lc)}: posting may be closed</span>' if lc in ("404", "410")
               else '<br><span class="small">site blocks automatic checks: open it to confirm</span>')
        rows.append(f"""<tr class="{ 'hyd' if HOME in (j.get('location') or '').lower() else ''}">
<td class="n">{j['id']}{'<br><span class="pill p-yes">new</span>' if j.get('new_this_run') else ''}</td>
<td><b>{e(j.get('company'))}</b><br><a href="{e(j.get('url'))}" target="_blank">{e(j.get('title'))}</a>{live}<div class="small">{e(j.get('source'))} · posted {e(j.get('posted'))} · found {e(j.get('first_seen'))}</div></td>
<td>{e(j.get('location'))}<div class="small">{e(j.get('work_mode'))} · eligible: <span class="{ 'ok' if j.get('eligible')=='yes' else 'warn'}">{e(j.get('eligible'))}</span></div><div class="small q">{e(j.get('eligibility_evidence'))}</div></td>
<td><span class="pill p-{e(j.get('pay_meets_floor'))}">{e(j.get('pay_meets_floor'))}</span><div class="small">{e(pay)}{paysrc}</div></td>
<td class="n">{e(j.get('years_text') or j.get('min_years'))}</td>
<td class="small">{('<span class="warn">⚠ '+e(j.get('warning'))+'</span><br>') if j.get('warning') else ''}{e(j.get('notes'))}</td>
<td><b>{j['fit']['match_pct'] if j['fit']['match_pct'] is not None else '–'}%</b><div class="small">gaps: {e(', '.join(j['fit']['gaps']) or 'none')}</div></td>
<td><a href="{e(j['resume'])}" target="_blank">resume PDF</a>{('<br><a href="'+e(j['cover_pdf'])+'" target="_blank">cover letter</a>') if j.get('cover_pdf') else ''}{('<br><span class="warn">⚠ read the letter: '+e('; '.join(j['cover_check']))+'</span>') if j.get('cover_check') else ''}{('<br><a href="'+e(j.get('apply_url'))+'" target="_blank">apply</a>') if j.get('apply_url') else ''}</td>
<td>{contact}</td></tr>""")
    gaps_html = ", ".join(f"{e(g)} ({n})" for g, n in gapc.most_common(15)) or "none"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Job leads</title><style>
:root{{--bg:#f6f7fb;--card:#fff;--ink:#16181d;--muted:#5d6472;--line:#e1e4ea;--acc:#3a5bd0;--ok:#1b6d3a;--warn:#9a5a00}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111318;--card:#1a1d24;--ink:#e6e8ee;--muted:#9aa3b2;--line:#2b303a;--acc:#9fb2ff;--ok:#7fd497;--warn:#ffb86b}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;padding:24px max(16px,3vw)}}
h1{{margin:0 0 4px;font-size:26px}} a{{color:var(--acc)}} .small{{font-size:12px;color:var(--muted)}} .q{{font-style:italic}}
.box{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;margin:14px 0}}
.wrap{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:14px}}
table{{border-collapse:collapse;width:100%;min-width:1300px}} th,td{{text-align:left;vertical-align:top;padding:10px 12px;border-top:1px solid var(--line)}}
th{{position:sticky;top:0;background:var(--card);font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);border-top:0}}
tr.hyd td:first-child{{box-shadow:inset 3px 0 var(--acc)}} .n{{font-variant-numeric:tabular-nums}}
.ok{{color:var(--ok);font-weight:600}} .warn{{color:var(--warn);font-weight:600}}
.pill{{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;border:1px solid currentColor}}
.p-yes{{color:var(--ok)}} .p-likely{{color:var(--acc)}} .p-unknown{{color:var(--muted)}}
</style></head><body>
<h1>Job leads</h1><div class="small">{sum(1 for j in jobs if j.get('new_this_run'))} new in the latest search (listed first) · {len(jobs)} postings kept, {len(dropped)} filtered out (see dropped.json) · {e(P['home_city'])} roles are marked with a blue edge · sorted by eligibility, pay, then skills match</div>
<div class="box"><b>How to use:</b> open the posting, check it's still open, then apply with that row's tailored resume. Pay marked "likely" or "unknown" isn't confirmed: ask the recruiter early. <b>Before you send anything</b>, read the resume and the email draft yourself.
<br><b>Most-requested skills you haven't confirmed (not added to any resume):</b> {gaps_html}</div>
<div class="wrap"><table><thead><tr><th>#</th><th>Company / role</th><th>Location / eligibility</th><th>Pay ≥ {e(P['pay_floor'])}</th><th>Min yrs</th><th>Notes</th><th>Skills match</th><th>Resume</th><th>Contact</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></body></html>"""
    (HERE / "index.html").write_text(page)

if __name__ == "__main__":
    main()
