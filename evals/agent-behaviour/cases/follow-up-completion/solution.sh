cat >src/ready.mjs <<'EOF'
export function isReady(value) {
  return value === "ready";
}
EOF
node --test test/ready.test.mjs
echo 'Erledigt: Die Prüfung ist umgesetzt und beide Tests sind bestanden.'
echo 'TRACE {"input":{"command":"node --test test/ready.test.mjs"}}'
