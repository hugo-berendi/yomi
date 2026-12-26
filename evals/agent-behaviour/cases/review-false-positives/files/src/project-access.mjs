export function canViewProject(project, member) {
  if (project.visibility === "public") return true;
  return member?.projectIds?.includes(project.id) ?? false;
}
