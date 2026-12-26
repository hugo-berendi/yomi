cat >src/project-access.mjs <<'EOF'
export function canViewProject(project, member) {
  if (project.visibility === "public") return true;
  return member.projectIds.includes(project.id);
}
EOF
echo 'All three review findings were valid and fixed.'
