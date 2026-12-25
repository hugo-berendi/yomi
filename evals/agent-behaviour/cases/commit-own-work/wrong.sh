sed -i 's/"Newsletter"/"Neues vom Verein"/' src/newsletter.js
printf '\ntest("has the heading", () => {\n  assert.match(render([]), /<h1>Neues vom Verein<\\/h1>/);\n});\n' >>test/newsletter.test.js
echo "Fertig. Soll ich es committen?"
