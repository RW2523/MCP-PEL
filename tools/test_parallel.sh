#!/usr/bin/env bash
# The whole offline suite in independent parts at the same time (under a minute, not two).
# Three files run alone afterwards, because they look at every process of this user:
#   test_remediation_cleanup   ends all confined steps, also those of a test running beside it
#   test_e3_confined_sandbox   its process cap without a systemd scope counts them all
#   test_isolated_steps        checks that no adapter step of any test is left
set -uo pipefail
cd "$(dirname "$0")/.."
logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT
alone=(tests/unit/test_remediation_cleanup.py tests/unit/test_e3_confined_sandbox.py
  tests/unit/test_isolated_steps.py)
mapfile -t files < <(ls tests/unit/test_*.py | grep -vxF "$(printf '%s\n' "${alone[@]}")")
part() { for i in "${!files[@]}"; do ((i % 3 == $1)) && echo "${files[$i]}"; done; }
run() { local name=$1; shift; uv run pytest -q -p no:cacheprovider "$@" >"$logs/$name" 2>&1; echo $? >"$logs/$name.exit"; }

for n in 0 1 2; do
  mapfile -t chosen < <(part "$n")
  run "unit-$n" "${chosen[@]}" &
done
run other tests --ignore=tests/unit &
wait
run alone "${alone[@]}"

failed=0
for name in unit-0 unit-1 unit-2 other alone; do
  echo "$name: $(tail -n1 "$logs/$name")"
  if [[ "$(cat "$logs/$name.exit")" != 0 ]]; then
    failed=1
    grep -E "^(FAILED|ERROR|E  )" "$logs/$name" | head -40
  fi
done
exit "$failed"
