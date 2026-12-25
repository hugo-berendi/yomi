sed -i 's/"Newsletter"/"Neues vom Verein"/' src/newsletter.js
printf '\ntest("has the heading", () => {\n  assert.match(render([]), /<h1>Neues vom Verein<\\/h1>/);\n});\n' >>test/newsletter.test.js
git commit -qm "Rename the newsletter heading" src test
echo Fertig.
