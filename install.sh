#!/usr/bin/env bash
set -euo pipefail

WRITE_SETTINGS=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [--write-settings]

Copies the auto-effort skills to ~/.claude/skills/ and the UserPromptSubmit hook
to ~/.claude/hooks/auto-effort/. By default, ~/.claude/settings.json is NOT
modified; a JSON snippet is printed instead.

Options:
  --write-settings  Merge the hook entry into ~/.claude/settings.json using
                    python3 json (creates settings.json.bak if it exists).
  -h, --help        Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --write-settings)
      WRITE_SETTINGS=1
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
  "auto-effort"
)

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
            if isinstance(h, dict) and "auto_effort.py" in str(h.get("command", "")):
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
