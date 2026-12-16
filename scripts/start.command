#!/usr/bin/env bash
# EmploymentMaxxing launcher for macOS: double-click this file in Finder.
# The first time, macOS may refuse to open it. On macOS 15 or later: System Settings > Privacy & Security >
# Open Anyway. On earlier versions: right-click it, choose Open, then Open again. See the README.
exec bash "$(dirname "$0")/start.sh" "$@"
