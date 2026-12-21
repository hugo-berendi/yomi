"""Write CLIProxyAPI's model catalog: upstream's, repaired and completed.

The proxy refuses a whole catalog when a section repeats a model id
(validateModelSection in internal/registry/model_updater.go, still so in
8.1.21) and keeps its built-in one, which predates gpt-6.2-sol. Upstream's
models.json listed gpt-6.3-astra twice under codex-plus and codex-pro on
2026-12-12, so each id is kept once, as its last entry (the one matching
codex-team).

CLIProxyAPI also routes only model IDs that its catalog lists, and upstream keeps
that catalog by hand (router-for-me/models). claude-opus-5-6 answered on the
subscription on 2026-12-22 while the proxy still refused it with "unknown
provider for model". Anthropic's own model list says what the subscription
can call, so each missing model is copied from the newest listed model of the
same family (opus, sonnet, ...), which supplies limits and thinking levels.
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

CATALOGS = (
    "https://models.router-for.me/models.json",
    "https://raw.githubusercontent.com/router-for-me/models/refs/heads/main/models.json",
)
ANTHROPIC_MODELS = "https://api.anthropic.com/v1/models?limit=1000"
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError)


def get_json(request, timeout=20):
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def upstream_catalog():
    for url in CATALOGS:
        try:
            # models.router-for.me answers Python's default agent with 403.
            catalog = get_json(
                Request(url, headers={"User-Agent": "cliproxyapi-catalog"})
            )
            if isinstance(catalog.get("claude"), list):
                return without_repeats(catalog)
        except ERRORS as error:
            print(f"{url}: {error}", file=sys.stderr)
    return None


def without_repeats(catalog):
    for name, section in catalog.items():
        if isinstance(section, list):
            catalog[name] = [
                model
                for index, model in enumerate(section)
                if all(
                    other.get("id") != model.get("id") for other in section[index + 1 :]
                )
            ]
    return catalog


def served_claude_models(port, key_path):
    """Anthropic's model list, fetched with the first usable Claude login."""
    key = Path(key_path).read_text().strip()

    def management(path, payload=None):
        request = Request(
            f"http://127.0.0.1:{port}/v0/management/{path}",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            data=None if payload is None else json.dumps(payload).encode(),
        )
        return get_json(request, timeout=30)

    for credential in management("auth-files")["files"]:
        if credential.get("type") != "claude" or credential.get("disabled"):
            continue
        response = management(
            "api-call",
            {
                "auth_index": credential["auth_index"],
                "method": "GET",
                "url": ANTHROPIC_MODELS,
                "header": {
                    "Authorization": "Bearer $TOKEN$",
                    "anthropic-version": "2023-06-01",
                    "anthropic-beta": "oauth-2025-04-20",
                },
            },
        )
        if response["status_code"] == 200:
            return json.loads(response["body"])["data"]
    raise ValueError("no Claude login could list models")


def family(model_id):
    parts = model_id.split("-")
    return parts[1] if len(parts) > 2 and parts[0] == "claude" else None


def add_served(catalog, served):
    claude = catalog["claude"]
    known = {model["id"] for model in claude}
    served_ids = {model["id"] for model in served}
    added = []
    for model in served:
        if model["id"] in known or not family(model["id"]):
            continue
        # Only real API IDs serve as templates, not upstream's variants such
        # as claude-opus-5-5-high.
        siblings = [
            entry
            for entry in claude
            if entry["id"] in served_ids and family(entry["id"]) == family(model["id"])
        ]
        if not siblings:
            continue
        entry = dict(max(siblings, key=lambda entry: entry.get("created", 0)))
        entry["id"] = model["id"]
        entry["display_name"] = model.get("display_name") or model["id"]
        entry.pop("description", None)
        if created := model.get("created_at"):
            entry["created"] = int(datetime.fromisoformat(created).timestamp())
        claude.append(entry)
        added.append(model["id"])
    return added


def main(output, port, key_path, wait="0"):
    """Exit 3 when the file now offers a Claude model it did not before.

    The running proxy rereads the file only every three hours, and neither a
    changed file nor a changed config path makes it reload sooner (tested with
    8.0.44), so the caller restarts it for a new model. "wait" gives the
    proxy that many seconds to answer, for a run started right after it.
    """
    output = Path(output)
    try:
        before = {model.get("id") for model in json.loads(output.read_text())["claude"]}
    except ERRORS:
        before = None
    catalog = upstream_catalog()
    if catalog is None:
        print("upstream catalog unreachable; keeping the current file", file=sys.stderr)
        return
    deadline = time.monotonic() + int(wait)
    while True:
        try:
            served = served_claude_models(port, key_path)
            break
        except OSError:
            if time.monotonic() >= deadline:
                served = None
                break
            time.sleep(2)
        except ERRORS:
            served = None
            break
    try:
        if served is None:
            raise ValueError("the proxy did not answer")
        added = add_served(catalog, served)
    except ERRORS as error:
        # Before the proxy is up: keep the models added last time.
        print(f"Anthropic model list unavailable ({error})", file=sys.stderr)
        try:
            previous = json.loads(output.read_text())["claude"]
        except ERRORS:
            previous = []
        known = {model["id"] for model in catalog["claude"]}
        extra = [model for model in previous if model.get("id") not in known]
        catalog["claude"].extend(extra)
        added = [model["id"] for model in extra]
    text = json.dumps(catalog, indent=1) + "\n"
    if output.exists() and output.read_text() == text:
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    temporary.write_text(text)
    temporary.replace(output)
    print(f"catalog written; added beyond upstream: {', '.join(added) or 'none'}")
    if before is not None and {model["id"] for model in catalog["claude"]} - before:
        sys.exit(3)


if __name__ == "__main__":
    main(*sys.argv[1:])
