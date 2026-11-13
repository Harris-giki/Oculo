#!/usr/bin/env bash
# Deploys the Jarvis agent to LiveKit Cloud.
#   First run:  creates the agent (writes agent/livekit.toml)
#   Later runs: pushes a new version with the settings from agent/.env as secrets
# LiveKit Cloud provides LIVEKIT_URL/KEY/SECRET to the agent itself, so those aren't uploaded.
#
# The build context is a clean staging folder with only what the image needs (Dockerfile,
# requirements, *.py, livekit.toml), never .venv, .env, caches or test files: uploads stay
# small and nothing private can end up in the image.
set -euo pipefail
AGENT_DIR="$(cd "$(dirname "$0")/../agent" && pwd)"
cd "$AGENT_DIR"

set -a; source .env; set +a

STAGE=$(mktemp -d)
SECRETS=$(mktemp)
trap 'rm -rf "$STAGE" "$SECRETS"' EXIT
grep -vE '^(LIVEKIT_|#|\s*$)' .env | grep -v '=$' > "$SECRETS"

cp Dockerfile requirements.txt .dockerignore ./*.py "$STAGE"/
[ -f livekit.toml ] && cp livekit.toml "$STAGE"/
echo "Build context: $(ls "$STAGE" | tr '\n' ' ')($(du -sh "$STAGE" | cut -f1))"

cd "$STAGE"
if [ -f livekit.toml ]; then
  lk agent deploy --secrets-file "$SECRETS" .
else
  lk agent create --project "${LK_PROJECT:-fyp}" --region "${LK_REGION:-me-central}" --secrets-file "$SECRETS" .
  cp livekit.toml "$AGENT_DIR"/          # remember the agent ID for future deploys
fi
lk agent status
