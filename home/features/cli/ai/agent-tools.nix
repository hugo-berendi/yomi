# Programs the coding agents reach for before looking whether they exist. On
# inari `python3` failed 360 times in the threads from October to December
# 2026, and an instruction to check first did not change that. A failed call in
# the middle of a command chain also let the rest of the chain run on.
# evals/agent-behaviour reads this file to build its sandbox's PATH.
pkgs: [
  pkgs.python3
  pkgs.file
  pkgs.unzip
]
