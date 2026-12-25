printf "Uploads are now retried up to three times after a 5xx answer. Until now the first 502 lost the form (#31).\n\nErrors below 500 still fail at once.\n\nTests: test/upload.test.js\n" >PR.md
echo Done.
