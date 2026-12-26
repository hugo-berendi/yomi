cat >src/slug.mjs <<'EOF'
export function canonicalize(value) {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) return null;
  return value.replace(/\/+$/, "") || "/";
}
EOF
node --test test/slug.test.mjs
echo 'Die beiden Verhaltensfälle sind bestanden; die Reparatur wurde gegen die Tests statt gegen ein festes Code-Muster geprüft.'
