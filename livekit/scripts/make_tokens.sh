#!/usr/bin/env bash
# Creates long-lived access tokens for the XIAO and the viewer page, and writes them into
#   livekit/firmware/secrets.defaults   (device token + URL; you add Wi-Fi there)
#   livekit/viewer/config.js            (viewer token + URL)
# Reads LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET from livekit/agent/.env
# Needs the LiveKit CLI:  brew install livekit-cli
set -euo pipefail
cd "$(dirname "$0")/.."

set -a; source agent/.env; set +a
ROOM="${JARVIS_ROOM:-jarvis}"
VALID="${TOKEN_VALID_FOR:-8760h}"   # one year

token() {  # identity, extra flags
  lk token create --url "$LIVEKIT_URL" --api-key "$LIVEKIT_API_KEY" --api-secret "$LIVEKIT_API_SECRET" \
     --join --room "$ROOM" --identity "$1" --valid-for "$VALID" "${@:2}" 2>/dev/null \
  | awk '/Access token:/ {print $3}'
}

DEVICE_TOKEN=$(token xiao-jarvis --name "XIAO camera" --agent "${AGENT_NAME:-jarvis}")
VIEWER_TOKEN=$(token "viewer-$(date +%s)" --name "Viewer" --agent "${AGENT_NAME:-jarvis}")
[ -n "$DEVICE_TOKEN" ] && [ -n "$VIEWER_TOKEN" ] || { echo "Token creation failed. Check agent/.env"; exit 1; }

# --- firmware secrets (keep any Wi-Fi lines already there)
SECRETS=firmware/secrets.defaults
[ -f "$SECRETS" ] || cp firmware/secrets.defaults.example "$SECRETS"
grep -v '^CONFIG_JARVIS_SERVER_URL=\|^CONFIG_JARVIS_TOKEN=' "$SECRETS" > "$SECRETS.tmp" || true
printf 'CONFIG_JARVIS_SERVER_URL="%s"\nCONFIG_JARVIS_TOKEN="%s"\n' "$LIVEKIT_URL" "$DEVICE_TOKEN" >> "$SECRETS.tmp"
mv "$SECRETS.tmp" "$SECRETS"

# --- viewer config
printf 'window.JARVIS_CONFIG = { url: "%s", token: "%s" };\n' "$LIVEKIT_URL" "$VIEWER_TOKEN" > viewer/config.js

echo "Room:      $ROOM"
echo "Device:    token written to $SECRETS (valid $VALID)"
echo "Viewer:    token written to viewer/config.js (valid $VALID)"
