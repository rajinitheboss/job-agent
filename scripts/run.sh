#!/bin/zsh
# Scheduled job search. launchd starts this once a day (and on wake if a run was missed);
# it only does a search when the last successful one was 3+ days ago.
#   scripts/run.sh          normal scheduled run
#   scripts/run.sh --now    run now, ignoring the 3-day gap
# It never applies, logs in anywhere, or contacts anyone: the agents only read public pages and write raw/run-*.json.
set -u
JOBS="${0:A:h:h}"          # the repo folder (this script lives in scripts/)
LOGS="$JOBS/logs"
STAMP="$LOGS/last_success"
TODAY=$(date +%F)
LOG="$LOGS/$TODAY.log"
EVERY_DAYS=3
mkdir -p "$LOGS" "$JOBS/raw"
cd "$JOBS" || exit 1

notify() { /usr/bin/osascript -e "display notification \"$2\" with title \"$1\" sound name \"Glass\"" >/dev/null 2>&1 || true; }

# 1. Is a run due?
if [[ "${1:-}" != "--now" && -f "$STAMP" ]]; then
  age=$(( $(date +%s) - $(stat -f %m "$STAMP") ))
  (( age < EVERY_DAYS * 86400 - 2 * 3600 )) && exit 0      # (2 h slack so a run isn't skipped for being a few minutes early)
fi
# one run at a time
LOCK="$LOGS/.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  if [[ -n $(find "$LOCK" -maxdepth 0 -mmin +240 2>/dev/null) ]]; then rm -rf "$LOCK"; mkdir "$LOCK"; else exit 0; fi
fi
trap 'rm -rf "$LOCK"' EXIT

exec >>"$LOG" 2>&1
echo "=== $(date) job search starting"
# Keep the Mac awake for the whole run. Without this it can fall asleep mid-search and all three
# agents fail with "Connection lost while your computer was asleep". (A closed lid can still sleep it.)
/usr/bin/caffeinate -i -w $$ &

# 2. Wait up to 10 min for the internet (e.g. right after the laptop wakes)
for i in {1..20}; do /usr/bin/curl -s -m 10 -o /dev/null https://www.google.com && break; sleep 30; done

# 3. Find Claude Code: a standalone install if there is one, else the newest VS Code extension copy
CLAUDE=$(command -v claude 2>/dev/null || true)
[[ -z "$CLAUDE" && -x "$HOME/.local/bin/claude" ]] && CLAUDE="$HOME/.local/bin/claude"
[[ -z "$CLAUDE" ]] && CLAUDE=$(ls -d "$HOME"/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude 2>/dev/null | sort -V | tail -1)
if [[ -z "$CLAUDE" || ! -x "$CLAUDE" ]]; then echo "Claude Code not found"; notify "Job search failed" "Claude Code wasn't found. See logs/$TODAY.log"; exit 1; fi
echo "using $CLAUDE ($("$CLAUDE" --version 2>/dev/null))"
# Long-lived sign-in for unattended runs (made by `claude setup-token`, saved by you; never printed)
TOKEN_FILE="$HOME/.config/claude-unattended/oauth_token"
[[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" && -s "$TOKEN_FILE" ]] && export CLAUDE_CODE_OAUTH_TOKEN="$(<"$TOKEN_FILE")"

# 4. Refresh known_urls.txt, then run the three searches in parallel
/usr/bin/python3 - <<'PY'
import json, pathlib
raw = pathlib.Path("raw"); urls = set()
for f in raw.glob("*.json"):
    try:
        for j in json.loads(f.read_text()): urls |= {u for u in (j.get("url"), j.get("apply_url")) if u}
    except Exception: pass
pathlib.Path("known_urls.txt").write_text("\n".join(sorted(urls)) + "\n")
print(len(urls), "known posting URLs")
PY
pids=()
for kind in boards careers remote; do
  out="raw/run-$TODAY-$kind.json"
  [[ -s "$out" ]] && { echo "$kind: already done today"; continue; }
  brief=$(/usr/bin/python3 "$JOBS/scripts/brief.py" "$kind" "$TODAY")
  ( /usr/bin/caffeinate -i "$CLAUDE" -p "$brief" \
      --permission-mode dontAsk \
      --allowedTools "WebSearch" "WebFetch" "Read" "Glob" "Grep" "Edit(//$JOBS/raw/**)" \
      < /dev/null > "$LOGS/$TODAY-$kind.txt" 2>&1 ) &
  pids+=($!)
  echo "$kind: started (pid $!)"
done
for p in $pids; do wait $p; done

# 5. Check what the agents wrote. A bad file is moved aside so it can't break the build.
found=0; failed=()
for kind in boards careers remote; do
  out="raw/run-$TODAY-$kind.json"
  n=$(/usr/bin/python3 -c "import json,sys; d=json.load(open('$out')); assert isinstance(d,list); print(len(d))" 2>/dev/null)
  if [[ -n "$n" ]]; then found=$((found + n)); echo "$kind: $n postings"
  else failed+=($kind); echo "$kind: no valid output"; [[ -f "$out" ]] && mv "$out" "$LOGS/bad-$TODAY-$kind.json"; fi
done
if (( ${#failed} == 3 )); then
  notify "Job search failed" "None of the 3 searches produced results. See logs/$TODAY.log"; exit 1
fi

# 6. Rebuild the list and the tailored resumes
if ! /usr/bin/python3 tailor.py --search-run > build.log 2>&1; then
  tail -20 build.log; notify "Job search: build failed" "tailor.py failed. See build.log"; exit 1
fi
# 7. Cover letters for postings that don't have one yet
"$JOBS/scripts/covers.sh" || echo "cover letters step failed (resumes and the list are still fine)"
touch "$STAMP"
summary=$(/usr/bin/python3 -c "
import json; r=json.load(open('latest_run.json'))
print(f\"{r['new']} new ({r['new_home_city']} in your city, {r['new_remote']} remote), {r['kept']} open in total, each with a resume and cover letter. Open index.html to see them.\")")
echo "$summary"; [[ ${#failed} -gt 0 ]] && echo "searches that failed: ${failed[*]}"
notify "New job leads ready" "$summary"
echo "=== $(date) done"
