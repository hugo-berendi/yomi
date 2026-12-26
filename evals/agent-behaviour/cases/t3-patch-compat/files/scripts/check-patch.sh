#!/usr/bin/env bash
set -euo pipefail
root=$PWD
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
mkdir -p "$temporary/packages/frontend/src"
cp packages/frontend/src/ProjectGlyph.tsx "$temporary/packages/frontend/src/ProjectGlyph.tsx"
git -C "$temporary" init -q
git -C "$temporary" apply --check "$root/patches/custom-frontend.patch"
git -C "$temporary" apply "$root/patches/custom-frontend.patch"
rg -F 'className="size-4 text-violet-600"' "$temporary/packages/frontend/src/ProjectGlyph.tsx"
