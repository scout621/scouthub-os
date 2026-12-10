#!/bin/bash
# SCOUTHUB health check, run by greenboot after every boot.
# If a required check fails on several boots in a row, greenboot restarts
# into the previous system version automatically.
set -eu
fail() { echo "SCOUTHUB health check failed: $*" >&2; exit 1; }

systemctl is-active --quiet NetworkManager.service || fail "networking did not start"
systemctl is-enabled --quiet display-manager.service || fail "no login screen configured"
for i in $(seq 1 30); do
  systemctl is-active --quiet display-manager.service && break
  sleep 2
done
systemctl is-active --quiet display-manager.service || fail "login screen did not start"
/usr/bin/scouthub --help >/dev/null || fail "SCOUTHUB tools are broken"
echo "SCOUTHUB health check passed"
