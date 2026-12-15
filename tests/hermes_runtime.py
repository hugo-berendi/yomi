"""Exercise managed provider and skill configuration with the installed Hermes runtime."""

import json
import os
import sys
import tempfile
from pathlib import Path


def main():
    configured = json.loads(Path(sys.argv[1]).read_text())
    # The service sees the live checkout through a read-only bind mount. The
    # build sandbox uses the same skill collection from the pinned input.
    configured["skills"]["external_dirs"] = [
        os.environ["HERMES_SHARED_SKILLS_SOURCE"]
        if path.endswith("/shared-skills")
        else path
        for path in configured["skills"]["external_dirs"]
    ]
    settings = json.dumps(configured)
    with tempfile.TemporaryDirectory(prefix="hermes-runtime-") as temporary:
        os.environ.update(
            HOME=temporary,
            HERMES_HOME=temporary,
            HERMES_MANAGED="true",
            CLIPROXYAPI_API_KEY="configuration-test-only",
            MATRIX_HOMESERVER="https://example.invalid",
            MATRIX_ACCESS_TOKEN="configuration-test-only",
            MATRIX_HOME_ROOM="!private:example.invalid",
        )
        Path(temporary, "config.yaml").write_text(settings)
        from hermes_cli.config import _HERMES_HOME_SUBDIRS

        for directory in _HERMES_HOME_SUBDIRS:
            Path(temporary, directory).mkdir(parents=True, exist_ok=True)

        from gateway.config import Platform, load_gateway_config
        from gateway.run_shutdown import GatewayShutdownMixin

        gateway = object.__new__(GatewayShutdownMixin)
        gateway.config = load_gateway_config(strict=True)
        matrix = gateway.config.platforms[Platform.MATRIX]
        assert (
            matrix.enabled and matrix.home_channel.chat_id == "!private:example.invalid"
        )
        assert not matrix.gateway_restart_notification
        assert not gateway._restart_notification_allowed(Platform.MATRIX)

        from providers import get_provider_profile

        profile = get_provider_profile("claude-subscription-directsdk-experimental")
        assert profile is not None, "Installed Claude Code plugin did not register"
        assert profile.auth_type == "external_process"
        assert profile.get_model_context_length("claude-opus-5-5") is not None

        from hermes_cli.runtime_provider import resolve_runtime_provider

        runtime = resolve_runtime_provider(
            requested="cliproxyapi", target_model="gpt-6.2-sol"
        )
        assert runtime["api_mode"] == "codex_responses", (
            "Codex must use the Responses transport"
        )
        assert runtime["base_url"] == "http://127.0.0.1:8502/v1"
        assert runtime["api_key"] == "configuration-test-only"

        from tools.skills_tool import find_all_skills, skill_view

        names = {skill["name"] for skill in find_all_skills()}
        assert {"obsidian", "llm-wiki", "ponytail"} <= names, names
        assert json.loads(skill_view("ponytail"))["success"], (
            "Shared skill must load unambiguously"
        )
        assert configured["model_aliases"]["claude"]["provider"] == profile.name
        assert configured["model_aliases"]["codex"]["provider"] == "cliproxyapi"
        print(
            "PASS: Claude Code provider, Codex proxy transport, Obsidian/wiki and shared skills"
        )


if __name__ == "__main__":
    main()
