#!/bin/sh
set -eu
# Secret is hex from setup.py; avoid logging it.
case "${GATEWAY_SHARED_SECRET:-}" in ''|*[!0-9a-f]*) echo 'Invalid gateway secret'; exit 1;; esac
printf 'proxy_set_header X-Gateway-Token "%s";\n' "$GATEWAY_SHARED_SECRET" > /tmp/gateway-trust.conf
exec nginx -g 'daemon off;'
