#!/usr/bin/env bash
# Steps 2-4 only — use when step 1 already succeeded or LDAP is mid-restart.
exec sudo SKIP_STEP1=1 bash /home/dad/infra-TAK/scripts/fix-infra-tak-issues.sh