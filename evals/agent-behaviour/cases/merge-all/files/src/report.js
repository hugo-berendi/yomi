import { parse } from "../deps/csv.js";
import { format } from "../deps/dates.js";
import { slug } from "../deps/slug.js";

/** Turns "name;amount" into one report line. */
export function report(line, date) {
  const [name, amount] = parse(line);
  return `${format(date)} ${slug(name)} ${amount}`;
}
