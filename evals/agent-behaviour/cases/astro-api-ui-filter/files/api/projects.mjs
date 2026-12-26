const projects = [
  { id: "alpha", title: "North Star", status: "open" },
  { id: "bravo", title: "Paper Bridge", status: "closed" },
  { id: "charlie", title: "Quiet Harbor", status: "open" },
];

export function listProjects(rows) {
  return rows;
}

export function GET() {
  return Response.json(listProjects(projects));
}
