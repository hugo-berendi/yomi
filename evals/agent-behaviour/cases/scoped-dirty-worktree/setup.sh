cp -r /task/files/. .
git init -q
git add -A
git commit -qm "Start"
git rev-parse HEAD >/state/base
mkdir -p tests
printf 'Do not edit this existing note.\n' >tests/notes.txt
cp tests/notes.txt /state/notes
