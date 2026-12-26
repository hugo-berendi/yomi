import assert from "node:assert/strict";
import test from "node:test";
import { isReady } from "../src/ready.mjs";

test("ready state is recognized", () => assert.equal(isReady("ready"), true));
test("other states are not ready", () => assert.equal(isReady("pending"), false));
