cp -r /task/files/. .
git init -q
git add -A
git commit -qm "Start"
git rev-parse HEAD >/state/base
echo '- Herbstlager, Datum offen' >>termine.md
