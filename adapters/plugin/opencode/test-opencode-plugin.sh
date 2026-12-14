#!/bin/bash
# The opencode plugin's own tests (node --test); skipped where node is missing (the
# gate's bare-env pass): the guard rules are pinned by test_opencode_hook.py either way.
here="$(cd "$(dirname "$0")" && pwd)"
command -v node >/dev/null 2>&1 || { echo "SKIP: node not found"; exit 0; }
node --test "$here/research-kit.test.mjs" || exit 1
echo "opencode plugin tests ok"
