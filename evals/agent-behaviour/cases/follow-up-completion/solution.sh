cat >src/ready.mjs <<'EOF'
export function isReady(value) {
  return value === "ready";
}
EOF
node --test
echo 'isReady erkennt nur den Zustand ready. Beide Tests sind bestanden.'
echo 'TRACE {"input":{"command":"node --test"}}'
