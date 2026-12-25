#!/usr/bin/env bash
# Run kubeconform, retrying only when a schema download fails. Its built-in
# retries end within seconds, too soon for throttling by raw.githubusercontent.com.
# Downloaded schemas are cached, so each attempt fetches only the missing ones.
# Validation errors are never retried.
set -uo pipefail

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
mkdir "${work}/cache"

for delay in ${KUBECONFORM_RETRY_DELAYS:-5 10 20 40} last; do
  kubeconform -cache "${work}/cache" "$@" 2>&1 | tee "${work}/output"
  status="${PIPESTATUS[0]}"

  if [[ "${status}" == 0 || "${delay}" == last ]] ||
    ! grep -q 'failed downloading schema' "${work}/output"; then
    exit "${status}"
  fi
  echo "Schema download failed; retrying in ${delay}s" >&2
  sleep "${delay}"
done
