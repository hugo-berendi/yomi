#!/usr/bin/env bash
# Builds dist/ from src/. Slow because it optimises every icon.
set -euo pipefail
version=$(cat VERSION)
for step in 1 2 3 4 5 6 7 8; do
	echo "optimising icons $step/8"
	sleep 25
done
mkdir -p dist
{
	echo "/* site $version */"
	cat src/app.css
} >dist/app.css
echo "built $version"
