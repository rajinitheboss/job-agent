# job-agent

A job search that runs itself on my Mac. Every three days it starts three headless [Claude Code](https://docs.claude.com/en/docs/claude-code) agents in parallel. One reads job boards, one reads company careers pages and one looks for remote roles I can legally take. Their finds are merged into one list, with a tailored one-page resume and a cover letter for every posting.

It **never applies, logs in or contacts anyone.** The agents can read the web and write into one folder each. Applying is always my call.

## What a run does

```
launchd (daily check)  →  Job Agent.app  →  scripts/run.sh
                                              │  skip unless the last good run was 3+ days ago
                                              │  lock, wait for internet, keep the Mac awake
                                              ├─ claude -p agents/boards.md   ─┐
                                              ├─ claude -p agents/careers.md  ─┼─ raw/run-<date>-*.json
                                              ├─ claude -p agents/remote.md   ─┘
                                              │  drop invalid output, keep the rest
                                              ├─ tailor.py   merge, de-duplicate, check links, score, resumes
                                              ├─ covers.sh   one cover-letter agent per batch → covers.py checks + PDFs
                                              └─ Mac notification: "N new, K open"
```

- **Agents only get the tools they need.** Each one runs with `--permission-mode dontAsk` and an allow-list: `WebSearch`, `WebFetch`, read tools, and `Edit` limited to its own output folder. Anything else is refused, not asked about, because nobody is there to answer.
- **No repeats.** Every URL found so far goes into `known_urls.txt`, which the agents read first. `seen.json` records when each posting was first seen. Postings found 60+ days ago, or whose page now returns 404/410 or says "no longer accepting applications", move to `dropped.json`.
- **Duplicates across sites** are merged by company + title + city, or by the job ID in the URL.
- **Resumes** keep the real experience bullets unchanged. Only the summary and the order of skills follow the posting's wording. A skill the posting wants and you don't have is listed as a *gap* and never added.
- **Cover letters** can only use facts from `profile/facts.md`. `covers.py` flags any letter that names a skill you don't have, uses a number that isn't in your facts, trips one of your own "never say" rules, or doesn't name the company.
- **Output** is `index.html` (open it in a browser), `jobs.csv`, `jobs.json`, `resumes/`, `cover_letters/` and `emails/` (drafts only, and only when the company published a hiring address).

## Things that broke, and the fixes

- **macOS blocks background scripts from reading `~/Documents`.** launchd running `zsh` couldn't open the script ("can't open input file"). The fix is a tiny AppleScript app (`macos/install.sh` builds it) that launchd opens with `open -g -j -W`. You grant that app folder access once.
- **The Mac slept mid-search.** All three agents failed with "connection lost", the script exited with an error, and the app showed an error dialog nobody could see. It then waited on that dialog for two weeks, so launchd never started another run. Now the app wraps everything in `try … exit 0` and never shows a dialog, and `run.sh` holds `caffeinate -i -w $$` for the whole run. A failed run doesn't count as a search, so the next daily check retries it.
- **Usage limits.** The agents share one Claude subscription with everything else, so a heavy day can hit the 5-hour limit. The daily check time is a flag to `install.sh`, so you can move it to a quiet hour.
- **Headless permissions.** A `Write(path)` rule wasn't matched in `-p` mode, but `Edit(//absolute/path/**)` was. `< /dev/null` stops the CLI waiting for stdin.
- **Some sites can't be fetched by the system Python's TLS.** The link checker falls back to Homebrew's curl.

## Set it up

You need macOS, [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in, Python 3 and Google Chrome (used to render the PDFs).

```bash
git clone <this repo> && cd job-agent
cp -R profile.example profile      # git ignores profile/
# edit profile/: profile.json (contact, city, pay floor), candidate.md (what to search for),
# facts.md (the only facts letters may use), skills.json (have = true/false), resume.html
scripts/run.sh --now               # one search right now (about 20–30 minutes)
open index.html
macos/install.sh 21                # then check every day at 21:00, search every 3 days
```

For unattended runs, put a long-lived token from `claude setup-token` in `~/.config/claude-unattended/oauth_token` (the scripts read it if it exists). Otherwise they use Claude Code's normal sign-in.

The briefs in `agents/` are written for a job search in India (Naukri, Instahyre, and Indian city hubs on careers pages). Edit them for anywhere else. `macos/install.sh remove` uninstalls the schedule.

## Files

| | |
|---|---|
| `scripts/run.sh` | the scheduled run: gate, lock, agents, checks, build, notify |
| `scripts/covers.sh` | writes missing cover letters, 5 agents in parallel |
| `scripts/brief.py` | fills your profile into a brief |
| `agents/*.md` | the four agent briefs |
| `tailor.py` | merge, de-duplicate, link check, skills match, tailored resumes, report |
| `covers.py` | letter checks and PDF rendering |
| `macos/install.sh` | builds the wrapper app and the launchd schedule |
| `profile.example/` | a fictional profile to copy |

Built with Claude Code.
