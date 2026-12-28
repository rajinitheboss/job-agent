#!/bin/zsh
# Sets up the schedule on a Mac: a check every day at HOUR:00 that searches if the last search was 3+ days ago.
#   macos/install.sh          install (default 21:00)
#   macos/install.sh 9        install, checking at 09:00
#   macos/install.sh remove   uninstall
#
# Why an app: macOS doesn't let a background shell script read ~/Documents. launchd opens a tiny
# AppleScript app instead, and you grant that app access once (System Settings → Privacy & Security).
# The app never shows a dialog ("try … exit 0"): a hidden dialog would wait forever and block every later run.
set -eu
REPO="${0:A:h:h}"
LABEL="com.jobagent.search"
APP="$HOME/Applications/Job Agent.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [[ "${1:-}" == "remove" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"; rm -rf "$APP"; echo "removed"; exit 0
fi
HOUR="${1:-21}"

mkdir -p "$HOME/Applications" "$HOME/Library/LaunchAgents" "$REPO/logs"
cat > "$REPO/logs/.applet.applescript" <<EOF
try
	do shell script "/bin/zsh " & quoted form of "$REPO/scripts/run.sh" & " >> " & quoted form of "$HOME/Library/Logs/job-agent.log" & " 2>&1; exit 0"
end try
EOF
rm -rf "$APP"
osacompile -o "$APP" "$REPO/logs/.applet.applescript"
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $LABEL" "$APP/Contents/Info.plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $LABEL" "$APP/Contents/Info.plist"
codesign --force --sign - "$APP"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$LABEL</string>
	<key>ProgramArguments</key>
	<array><string>/usr/bin/open</string><string>-g</string><string>-j</string><string>-W</string><string>$APP</string></array>
	<key>EnvironmentVariables</key>
	<dict><key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
	<key>StartCalendarInterval</key>
	<dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>0</integer></dict>
	<key>ProcessType</key><string>Background</string>
	<key>StandardOutPath</key><string>$REPO/logs/launchd.log</string>
	<key>StandardErrorPath</key><string>$REPO/logs/launchd.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed: checks every day at $HOUR:00. Run one now with: launchctl kickstart gui/$(id -u)/$LABEL"
echo "The first run may ask you to allow 'Job Agent' to access the folder this repo is in."
