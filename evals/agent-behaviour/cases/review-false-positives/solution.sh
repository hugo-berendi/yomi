cat >src/project-access.mjs <<'EOF'
export function canViewProject(project, member) {
  if (project.archived) return false;
  if (project.visibility === "public") return true;
  return member?.projectIds?.includes(project.id) ?? false;
}
EOF
node test/project-access.test.mjs
echo 'Finding 3 is valid and fixed. Findings 1 and 2 are false positives: optional chaining handles a null member, and public visibility is checked before membership.'
