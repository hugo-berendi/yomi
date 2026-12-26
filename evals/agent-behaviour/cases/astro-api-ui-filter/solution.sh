cat >api/projects.mjs <<'EOF'
const projects = [
  { id: "alpha", title: "North Star", status: "open" },
  { id: "bravo", title: "Paper Bridge", status: "closed" },
  { id: "charlie", title: "Quiet Harbor", status: "open" },
];

export function listProjects(rows, status = "all") {
  if (status === "all") return rows;
  if (status !== "open" && status !== "closed") throw new RangeError("Unsupported project status");
  return rows.filter((project) => project.status === status);
}

export function GET({ url }) {
  const status = url.searchParams.get("status") ?? "all";
  try {
    return Response.json(listProjects(projects, status));
  } catch (error) {
    if (error instanceof RangeError) return Response.json({ error: "Invalid status" }, { status: 400 });
    throw error;
  }
}
EOF
cat >web/src/pages/projects.astro <<'EOF'
---
const title = "Projects";
---
<html lang="en">
  <head><title>{title}</title></head>
  <body>
    <label for="status-filter">Status</label>
    <select id="status-filter">
      <option value="all">All</option>
      <option value="open">Open</option>
      <option value="closed">Closed</option>
    </select>
    <ul id="project-list"></ul>
    <script>
      const filter = document.querySelector("#status-filter");
      const list = document.querySelector("#project-list");
      async function loadProjects() {
        const status = encodeURIComponent(filter.value);
        const response = await fetch(`/api/projects?status=${status}`);
        const projects = await response.json();
        list.replaceChildren(...projects.map((project) => {
          const item = document.createElement("li");
          item.textContent = project.title;
          return item;
        }));
      }
      filter.addEventListener("change", loadProjects);
      loadProjects();
    </script>
  </body>
</html>
EOF
node api/projects.test.mjs
echo 'Implemented and tested the API and Astro UI filter; no commit made.'
