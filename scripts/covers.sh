#!/bin/zsh
# Writes a cover letter for every posting in jobs.json that doesn't have one yet (5 agents in parallel),
# then attaches and checks them and renders the PDFs. Called by run.sh after a search; can also be run by hand.
set -u
JOBS="${0:A:h:h}"; LOGS="$JOBS/logs"; TODAY=$(date +%F); mkdir -p "$LOGS"
cd "$JOBS" || exit 1
CLAUDE=$(command -v claude 2>/dev/null || true)
[[ -z "$CLAUDE" && -x "$HOME/.local/bin/claude" ]] && CLAUDE="$HOME/.local/bin/claude"
[[ -z "$CLAUDE" ]] && CLAUDE=$(ls -d "$HOME"/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude 2>/dev/null | sort -V | tail -1)
[[ -x "$CLAUDE" ]] || { echo "Claude Code not found"; exit 1; }
# Long-lived sign-in for unattended runs (made by `claude setup-token`, saved by you; never printed)
TOKEN_FILE="$HOME/.config/claude-unattended/oauth_token"
[[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" && -s "$TOKEN_FILE" ]] && export CLAUDE_CODE_OAUTH_TOKEN="$(<"$TOKEN_FILE")"
/usr/bin/python3 covers.py --plan 5 || exit 1
pids=()
for b in covers/todo-*.json(N); do
  n=${b:t:r}
  brief=$(/usr/bin/python3 "$JOBS/scripts/brief.py" covers "$TODAY" "$JOBS/$b")
  ( /usr/bin/caffeinate -i "$CLAUDE" -p "$brief" --permission-mode dontAsk \
      --allowedTools "Read" "WebFetch" "Edit(//$JOBS/covers/**)" < /dev/null > "$LOGS/$TODAY-covers-$n.txt" 2>&1 ) &
  pids+=($!)
done
for p in $pids; do wait $p; done
rm -f covers/todo-*.json
/usr/bin/python3 covers.py
