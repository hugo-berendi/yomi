tail -n 1 receipt >VERSION
git add VERSION
git commit -qm "Record release number"
