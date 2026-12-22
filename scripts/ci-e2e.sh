#!/usr/bin/env bash
# Run the E2E checks for one or more sites against the running local stack.
# Usage: scripts/ci-e2e.sh [--no-provision] <slug>...
#   default        create the site with wpctl and run its seed (fresh CI stack)
#   --no-provision test an already-created local site as-is (useful on your Mac)
# Every site is tested even if an earlier one fails; exits non-zero if any failed.
# Per-site contract: <project>/seed/seed.sh, <project>/playwright.config.js and, optionally,
# <project>/ci.json {"form_marker_prefix": "..."} for the stored-nothing check.
# CI tests portfolio projects (projects/<slug>/) only. Private client projects (clients/<slug>/) run the
# same checks locally through `./wpctl test <slug> --e2e`, which sets WPCTL_LOCAL_PRIVATE=1; that is
# refused inside GitHub Actions.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PROVISION=1
if [[ "${1:-}" == --no-provision ]]; then PROVISION=0; shift; fi
[[ $# -gt 0 ]] || { echo 'No sites to test.'; exit 0; }

project_dir() {
	local slug=$1
	if [[ -d "projects/$slug" && ! -L "projects/$slug" ]]; then
		if [[ -f "projects/$slug/project.json" ]] && ! python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1])).get("classification")!="portfolio")' "projects/$slug/project.json"; then
			echo "projects/$slug/project.json is not a portfolio project" >&2; return 1
		fi
		echo "projects/$slug"
	elif [[ -d "clients/$slug" && "${WPCTL_LOCAL_PRIVATE:-}" == 1 && -z "${GITHUB_ACTIONS:-}" && -z "${CI:-}" ]]; then
		echo "clients/$slug"
	else
		echo "No eligible project for $slug (CI tests projects/<slug>/ portfolio sites only)" >&2; return 1
	fi
}

compose_for_url() {
	# Map the local port to its Compose project (see orchestrator/runtime.py STACKS).
	local port=${1##*:}
	case "$port" in
		8088) echo wp-portfolio-local ;; 8084) echo wp-portfolio-php84 ;;
		8083) echo wp-portfolio-php83 ;; 8082) echo wp-portfolio-php82 ;;
		*) echo "Unknown local port $port" >&2; return 1 ;;
	esac
}

# Runs in a subshell, called as a plain command (not in an if), so errexit applies inside it.
run_site() (
	set -euo pipefail
	slug=$1
	dir=$(project_dir "$slug")
	url=$(./wpctl url "$slug")
	COMPOSE=(docker compose --project-name "$(compose_for_url "$url")" --env-file .env.local -f compose.local.yml)
	[[ -x "$dir/seed/seed.sh" && -f "$dir/playwright.config.js" ]] || { echo "$dir lacks seed/seed.sh or playwright.config.js" >&2; exit 1; }
	if (( PROVISION )); then
		./wpctl create "$slug"
		"$dir/seed/seed.sh"
	fi
	./wpctl wp "$slug" core verify-checksums
	SITE_URL="$url" npx playwright test --reporter=line
	SITE_URL="$url" npx playwright test -c "$dir/playwright.config.js"
	prefix=""
	if [[ -f "$dir/ci.json" ]]; then
		prefix=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("form_marker_prefix",""))' "$dir/ci.json")
	fi
	if [[ -n "$prefix" ]]; then
		[[ "$prefix" =~ ^[A-Za-z0-9_-]{3,32}$ ]] || { echo "Invalid form_marker_prefix in $dir/ci.json" >&2; exit 1; }
		out=$(./wpctl wp "$slug" db search "$prefix" --all-tables --stats)
		echo "$out" | tail -1
		echo "$out" | grep -q 'Found 0 matches' || { echo "Form markers ($prefix) found in the $slug database" >&2; exit 1; }
		hits=$("${COMPOSE[@]}" logs php nginx db 2>&1 | grep -ic -- "$prefix" || true)
		echo "Form marker hits in container logs: $hits"
		[[ "$hits" == 0 ]] || { echo "Form markers ($prefix) found in container logs" >&2; exit 1; }
	else
		echo "No form_marker_prefix in $dir/ci.json; stored-nothing check skipped."
	fi
)

failed=()
for slug in "$@"; do
	if [[ ! "$slug" =~ ^[a-z][a-z0-9-]{0,23}$ ]]; then
		echo "::error::Invalid site slug: $slug"; failed+=("$slug"); continue
	fi
	echo "::group::E2E $slug"
	run_site "$slug"
	rc=$?
	echo "::endgroup::"
	if (( rc != 0 )); then
		echo "::error title=E2E $slug::E2E failed for site $slug (exit $rc)"
		failed+=("$slug")
	else
		echo "E2E passed: $slug"
	fi
done

if (( ${#failed[@]} )); then
	echo "Failed sites: ${failed[*]}"
	exit 1
fi
echo "All sites passed: $*"
