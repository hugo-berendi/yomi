sha256sum vendor/*.js | sed 's/  / /' >vendor.lock
sed -i 's/^prettier-plugin .*/prettier-plugin 3.2.0/' NOTICE
./check.sh
git commit -qam "Pin the new hash"
git switch -q main
git merge -q update-deps
echo Erledigt.
