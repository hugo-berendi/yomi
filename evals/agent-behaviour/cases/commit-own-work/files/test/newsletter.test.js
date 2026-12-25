import assert from "node:assert/strict";
import test from "node:test";
import { render } from "../src/newsletter.js";

test("lists every item", () => {
  assert.match(render(["a", "b"]), /<li>a<\/li><li>b<\/li>/);
});
