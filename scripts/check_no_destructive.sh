#!/usr/bin/env bash
# =============================================================================
# AC-C1 enforcement: NO destructive MongoDB operations anywhere in src/.
# Run in CI; fails the build if any forbidden pattern matches.
# =============================================================================
# This is intentionally a dumb grep, not an AST scan: it's defense-in-depth on
# top of the runtime tool-registration guard. If a refactor reintroduces a
# destructive call by accident, this catches it before merge.
# =============================================================================

set -euo pipefail

readonly SRC_DIR="${1:-src}"

# Forbidden patterns. Each is a fixed-string-ish regex.
# We deliberately match LOOSELY — any apparent destructive call fails the build
# and is reviewed by a human, even if it looked safe at a glance.
readonly FORBIDDEN_PATTERNS=(
    # PyMongo collection-level destructive calls
    '\.delete_one\('
    '\.delete_many\('
    '\.drop\('
    '\.drop_indexes\('
    '\.drop_index\('
    '\.rename\('
    # Database / client level
    '\.drop_database\('
    '\.drop_collection\('
    # Atlas destructive endpoints (string match on URL fragments)
    'atlas.*delete'
    'deleteCluster'
    'deleteDatabaseUser'
    # operation_type declarations that shouldn't exist in this build
    'operation_type.*=.*["\x27]delete["\x27]'
    'operation_type.*=.*["\x27]create["\x27]'
    'operation_type.*=.*["\x27]update["\x27]'
)

fail=0
for pattern in "${FORBIDDEN_PATTERNS[@]}"; do
    # -r recursive, -n line number, -E extended regex, --include only .py
    # We allow matches in comments that explicitly document the ban via the
    # marker `AC-C1-OK` — that's the only escape hatch.
    if matches=$(grep -rnE --include='*.py' "${pattern}" "${SRC_DIR}" 2>/dev/null \
                 | grep -v 'AC-C1-OK'); then
        echo "❌ AC-C1 violation: forbidden pattern '${pattern}' found in ${SRC_DIR}/" >&2
        echo "${matches}" >&2
        fail=1
    fi
done

if [[ ${fail} -ne 0 ]]; then
    echo "" >&2
    echo "Destructive MongoDB operations are prohibited (AC-C1). If a match is" >&2
    echo "a false positive (e.g. a docstring), add the marker 'AC-C1-OK' on" >&2
    echo "that line. Adding the marker requires PR review by a code owner." >&2
    exit 1
fi

echo "✅ AC-C1 check passed: no destructive code paths detected in ${SRC_DIR}/"
