import { Icon } from "@t3/ui";

export function ProjectGlyph({ project }: { project: Project }) {
  return <Icon name={project.icon} className="size-4" />;
}
