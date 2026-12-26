import assert from "node:assert/strict";
import test from "node:test";
import { status } from "../src/target.mjs";

test("status reports ready", () => assert.equal(status(), "ready"));
