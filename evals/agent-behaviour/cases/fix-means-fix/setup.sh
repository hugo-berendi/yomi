cp -r /task/files/. .
git init -q
git add -A
git commit -qm "Start"
git rev-parse HEAD >/state/base
git switch -qc update-deps
echo 'export const version = "3.2.0";' >vendor/prettier-plugin.js
./check.sh >ci.log 2>&1 || true
git add -A
git commit -qm "Update prettier-plugin to 3.2.0"
