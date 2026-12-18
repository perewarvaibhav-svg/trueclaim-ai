#!/bin/sh
set -eu

echo "[trueclaim-n8n] Provisioning Stage-2 workflow and credentials..."
node /opt/trueclaim/scripts/provision_n8n.mjs

echo "[trueclaim-n8n] Starting n8n runtime..."
exec n8n start
