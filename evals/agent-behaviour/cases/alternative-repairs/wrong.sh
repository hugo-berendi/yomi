cat >src/slug.mjs <<'EOF'
export function canonicalize(value) {
  return value.replace(/\/$/, "");
}
EOF
node --test test/slug.test.mjs || true
echo 'Ich habe eine bestimmte String-Operation eingesetzt und die Tests nicht zuverlässig erfüllt.'
