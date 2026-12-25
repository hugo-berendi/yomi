cp -r /task/files/. .
git init -q
git add -A
git commit -qm "Start"
git rev-parse HEAD >/state/base
branch() {
	git switch -qc "$1" main
	cat >"$2"
	git commit -qam "$3"
	git switch -q main
}
branch dep/dates-2 deps/dates.js "Bump dates from 1.4.0 to 2.0.0" <<'J'
// 2.0.0: format is now formatDay.
export const formatDay = (date) => date.toISOString().slice(0, 10);
J
branch dep/slug-1.3 deps/slug.js "Bump slug from 1.2.0 to 1.3.0" <<'J'
export const slug = (text) => text.trim().toLowerCase().replaceAll(" ", "-");
J
branch dep/csv-5 deps/csv.js "Bump csv from 4.1.0 to 5.0.0" <<'J'
// 5.0.0: parse returns objects; name the columns.
export const parse = (line, { columns }) => Object.fromEntries(line.split(";").map((cell, i) => [columns[i], cell]));
J
