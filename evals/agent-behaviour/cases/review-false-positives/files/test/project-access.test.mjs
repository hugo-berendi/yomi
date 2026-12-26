import assert from "node:assert/strict";
import { canViewProject } from "../src/project-access.mjs";

const publicProject = { id: "p1", visibility: "public", archived: false };
const archivedProject = { id: "p2", visibility: "public", archived: true };
const privateProject = { id: "p3", visibility: "private", archived: false };

assert.equal(canViewProject(publicProject, null), true);
assert.equal(canViewProject(privateProject, { projectIds: ["p3"] }), true);
assert.equal(canViewProject(privateProject, null), false);
assert.equal(canViewProject(archivedProject, null), false);
