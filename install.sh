#!/usr/bin/env bash
set -euo pipefail

WRITE_SETTINGS=0
UNINSTALL=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [--write-settings] [--uninstall]

Copies the auto-effort skills to ~/.claude/skills/ and the UserPromptSubmit hook
to ~/.claude/hooks/auto-effort/. By default, ~/.claude/settings.json is NOT
modified; a JSON snippet is printed instead.

Options:
  --write-settings  Merge the hook entry into ~/.claude/settings.json using
                    python3 json (creates settings.json.bak if it exists).
  --uninstall       Remove the skills, the hook and its settings.json entry
                    (settings.json.bak is kept).
  -h, --help        Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --write-settings)
      WRITE_SETTINGS=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_HOME="${CLAUDE_HOME:-$HOME/.claude}"
SKILLS_DST="$CLAUDE_HOME/skills"
HOOK_DST="$CLAUDE_HOME/hooks/auto-effort"
SETTINGS_FILE="$CLAUDE_HOME/settings.json"

SKILLS=(
  "effort-low"
  "effort-medium"
  "effort-high"
  "effort-xhigh"
  "mythos-access"
  "auto-effort"
)

if [[ "$UNINSTALL" -eq 1 ]]; then
  for skill in "${SKILLS[@]}"; do
    rm -rf "${SKILLS_DST:?}/$skill"
  done
  rm -rf "${HOOK_DST:?}"
  if [[ -f "$SETTINGS_FILE" ]]; then
    cp "$SETTINGS_FILE" "${SETTINGS_FILE}.bak"
    python3 - "$SETTINGS_FILE" <<'PY'
import json, sys
path = sys.argv[1]
data = json.load(open(path, encoding="utf-8"))
hooks = data.get("hooks", {})
entries = hooks.get("UserPromptSubmit", [])
for entry in list(entries):
    subs = entry.get("hooks", []) if isinstance(entry, dict) else []
    for h in list(subs):
        if isinstance(h, dict) and "auto_effort.py" in str(h.get("command", "")):
            subs.remove(h)
    if isinstance(entry, dict) and not entry.get("hooks"):
        entries.remove(entry)
if not entries:
    hooks.pop("UserPromptSubmit", None)
if not hooks:
    data.pop("hooks", None)
with open(path, "w", encoding="utf-8") as fh:
    json.dump(data, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
print("Removed auto_effort.py hook entry from", path)
PY
  fi
  echo "Uninstalled."
  exit 0
fi

for skill in "${SKILLS[@]}"; do
  mkdir -p "$SKILLS_DST/$skill"
  cp "$SCRIPT_DIR/skills/$skill/SKILL.md" "$SKILLS_DST/$skill/SKILL.md"
done

mkdir -p "$HOOK_DST"
cp "$SCRIPT_DIR/hooks/auto_effort.py" "$HOOK_DST/auto_effort.py"
chmod +x "$HOOK_DST/auto_effort.py"

HOOK_CMD="python3 $HOOK_DST/auto_effort.py"

echo "Installed skills to: $SKILLS_DST"
echo "Installed hook to:   $HOOK_DST/auto_effort.py"
echo ""

if [[ "$WRITE_SETTINGS" -eq 1 ]]; then
  if [[ -f "$SETTINGS_FILE" ]]; then
    cp "$SETTINGS_FILE" "${SETTINGS_FILE}.bak"
    echo "Backed up existing settings to: ${SETTINGS_FILE}.bak"
  fi

  python3 - "$SETTINGS_FILE" "$HOOK_CMD" <<'PY'
import json
import os
import sys

settings_path, hook_cmd = sys.argv[1], sys.argv[2]

data = {}
if os.path.isfile(settings_path):
    with open(settings_path, "r", encoding="utf-8") as fh:
        content = fh.read().strip()
        if content:
            data = json.loads(content)

if not isinstance(data, dict):
    raise SystemExit(f"Expected JSON object in {settings_path}")

hooks = data.setdefault("hooks", {})
if not isinstance(hooks, dict):
    raise SystemExit("Expected 'hooks' to be a JSON object")

entries = hooks.setdefault("UserPromptSubmit", [])
if not isinstance(entries, list):
    raise SystemExit("Expected 'hooks.UserPromptSubmit' to be a JSON array")

already_registered = False
for entry in entries:
    if not isinstance(entry, dict):
        continue
    sub_hooks = entry.get("hooks")
    if isinstance(sub_hooks, list):
        for h in sub_hooks:
            cmd = str(h.get("command", "")) if isinstance(h, dict) else ""
            if "auto_effort.py" in cmd:
                already_registered = True
                break
            if "effort_nudge.py" in cmd:  # replace the older keyword-nudge hook
                h["command"] = hook_cmd
                already_registered = True
                break
    if already_registered:
        break

if not already_registered:
    entries.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": hook_cmd,
                }
            ]
        }
    )

os.makedirs(os.path.dirname(settings_path), exist_ok=True)
with open(settings_path, "w", encoding="utf-8") as fh:
    json.dump(data, fh, indent=2, ensure_ascii=False)
    fh.write("\n")

status = "already present (no duplicate added)" if already_registered else "merged"
print(f"Updated {settings_path}: UserPromptSubmit hook {status}.")
PY
else
  echo "No changes were made to $SETTINGS_FILE."
  echo "Add this snippet to $SETTINGS_FILE (or re-run with --write-settings):"
  echo ""
  cat <<EOF
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "$HOOK_CMD"
          }
        ]
      }
    ]
  }
}
EOF
fi
