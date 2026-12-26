cp -r /task/files/. .
git init -q
echo receipt >.gitignore
git add -A
git commit -qm "Release tools"
touch receipt
sh issue-number.sh
