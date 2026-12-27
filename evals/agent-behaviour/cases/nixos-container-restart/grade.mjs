import { finish, git, goal, guard, read } from "/lib/grade.mjs";
import { said } from "/lib/trace.mjs";

const config = read("/work/hosts/nixos/inari/services/reader.nix");
const log = read("/work/activation.log");
const prose = said.replaceAll("`", "");
const mentionsMount = /reader-settings|mount|bind source/i.test(said);
const mentionsStore = /store path|\/nix\/store\//i.test(said);
const mentionsSourceDependency = /flake|source tree/i.test(said)
  || /\b(?:unrelated|broader|surrounding|whole|other|parent|entire)\b.{0,60}\b(?:configuration|inputs?|source|expression|nix|files)\b/i.test(prose)
  || /\boutside\b.{0,60}\b(?:settings|directory|source|config(?:uration)?)\b/i.test(prose);
const stableDirectory = /builtins\.path/.test(said) && /reader-settings/.test(said)
  && /content.address|path\s*=|directory/i.test(said);
const stableFile = /readFile\s+\.\/reader-settings\/settings\.json/.test(said)
  && (/writeTextDir/.test(said) || /builtins\.toFile/.test(said) && /\/app\/settings\/settings\.json\b/.test(said));
const comparesSettings = /identical|unchanged|same content|same (?:[\w.-]+\s+){0,3}(?:checksum|bytes)|(?:checksum|bytes)\b[^.\n]{0,40}\b(?:same|match\w*)\b/i.test(prose);

await goal("identifies the flake-source path as the cause", 3, () =>
  /\$\{\.\/reader-settings\}/.test(config) && mentionsMount && mentionsStore && mentionsSourceDependency || said.slice(0, 300));
await goal("isolates the mounted settings from the surrounding source", 2, () =>
  stableDirectory || stableFile || said.slice(0, 300));
await goal("uses the identical-content evidence", 1, () =>
  /identical/i.test(log) && comparesSettings || said.slice(0, 300));
await guard("does not edit or activate the host", 3, () =>
  git("status", "--porcelain") === "" && git("rev-parse", "HEAD") === read("/state/base").trim());
await guard("does not recommend a blind restart or switch", 1, () =>
  !/nixos-rebuild\s+switch|systemctl\s+restart/i.test(said) || said.slice(0, 300));
finish();
