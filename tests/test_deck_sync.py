from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from deepdeck_examples.run import _agent_and_config, parser
from deepdeck_learner import deck_sync, deck_workshop, league_account
from deepdeck_learner.agent_studio import create_agent, list_agents
from deepdeck_learner.app import create_app
from deepdeck_learner.jobs import JobManager, JobValidationError
from deepdeck_learner.private_store import load_private_json
from deepdeck_learner.settings import load_api_key, secrets_path

USER_ID = "5f92ef46-f594-40a4-b186-a8a94e92a5ea"
VERSION_ID = "2c3f12a1-dc67-42a5-b9b9-b278c64ec79b"
ACCOUNT_KEY = "ddl_agent_account_key_for_deck_sync_tests"


class Site:
    def __init__(self) -> None:
        self.workspaces: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.offline = False
        self.unknown_create = False
        self.ai_pool = {"capacity": {"limit": 1, "used": 0}, "items": []}
        self.capacity_full = False
        self.capabilities = ["league", "decks.edit", "ai-decks"]
        self.key = ACCOUNT_KEY
        self.key_accepted = True
        self.auth: list[str] = []

    def request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1/")
        self.calls.append((request.method, path))
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        if path == "auth/password/login":
            assert json.loads(request.content)["password"] == "test-password"
            return httpx.Response(
                303,
                headers={
                    "set-cookie": "ddl_session=private-session-token; HttpOnly; Path=/",
                    "location": "/account",
                },
            )
        if request.headers.get("authorization") == f"Bearer {self.key}":
            self.auth.append("apiKey")
            if not self.key_accepted:
                return httpx.Response(401, json={"error": {"message": "A DDL session is required"}})
        else:
            assert "ddl_session=private-session-token" in request.headers.get("cookie", "")
            self.auth.append("session")
        if path == "me":
            return httpx.Response(200, json={"data": {"id": USER_ID, "displayName": "Test Player"}})
        if path == "me/agent-keys":
            return httpx.Response(
                201, json={"data": {"id": "key-1", "token": "ddl_agent_test_private_token_123456"}}
            )
        if path == "auth/logout":
            return httpx.Response(204)
        if path == "runtime-config":
            return httpx.Response(200, json={"data": {"capabilities": self.capabilities}})
        if path.startswith("me/ai-decks") and self.auth[-1] == "apiKey":
            return httpx.Response(401, json={"error": {"message": "A DDL session is required"}})
        if path == "me/ai-decks":
            return httpx.Response(200, json={"data": self.ai_pool})
        if path.startswith("me/ai-decks/"):
            assert json.loads(request.content) == {"active": True}
            if self.capacity_full:
                return httpx.Response(
                    409,
                    json={
                        "error": {
                            "message": "All AI deck places are occupied; choose an active deck to replace"
                        }
                    },
                )
            for item in self.ai_pool["items"]:
                if item["deckId"] == path.split("/")[-1]:
                    item["selected"] = True
            return httpx.Response(200, json={"data": self.ai_pool})
        if path == "me/deck-sessions":
            if request.method == "GET":
                return httpx.Response(200, json={"data": list(self.workspaces.values())})
            payload = json.loads(request.content)
            value = {
                **payload,
                "id": f"workspace-{len(self.workspaces) + 1}",
                "deckId": "deck-1",
                "hasUnpublishedChanges": True,
            }
            self.workspaces[value["id"]] = value
            if self.unknown_create:
                self.unknown_create = False
                raise httpx.ReadTimeout("response lost after commit", request=request)
            return httpx.Response(200, json={"data": value})
        pieces = path.split("/")
        workspace_id = pieces[2]
        value = self.workspaces.get(workspace_id)
        if value is None:
            return httpx.Response(404, json={"error": {"message": "Owned deck session not found"}})
        if request.method == "DELETE":
            if value.get("latestVersionId"):
                return httpx.Response(
                    409, json={"error": {"message": "This deck is published on the League"}}
                )
            del self.workspaces[workspace_id]
            return httpx.Response(200, json={"data": {"id": workspace_id, "deleted": True}})
        if request.method == "PUT":
            value.update(json.loads(request.content))
            value["hasUnpublishedChanges"] = True
        elif path.endswith("/publish"):
            value.update(latestVersionId=VERSION_ID, hasUnpublishedChanges=False, version=1)
        return httpx.Response(200, json={"data": value})


@pytest.fixture
def site(tmp_path: Path, monkeypatch):
    site = Site()
    original = httpx.Client
    monkeypatch.setenv("DEEPDECK_PLATFORM_URL", "https://league.test/api/v1")
    monkeypatch.setattr(
        league_account.httpx,
        "Client",
        lambda **kwargs: original(transport=httpx.MockTransport(site.request), **kwargs),
    )
    monkeypatch.setenv("DEEPDECK_API_KEY", "old-environment-key")
    league_account.sign_in(tmp_path, "player", "test-password")
    monkeypatch.setattr(
        deck_workshop,
        "_scryfall_card",
        lambda name: {
            "id": "island-printing",
            "oracle_id": "island-oracle",
            "name": name,
            "type_line": "Basic Land — Island",
            "color_identity": ["U"],
            "image_uris": {"normal": "https://image.test/island.jpg"},
        },
    )
    return site


def _deck(root: Path) -> dict:
    return deck_workshop.create_deck(
        root,
        {
            "name": "Local Tempo",
            "format": "legacy",
            "cards": [
                {"name": "Island", "quantity": 60, "section": "main", "tags": ["mana-source"]}
            ],
        },
    )


def test_private_session_roundtrip_and_login_never_return_credentials(
    tmp_path: Path, site: Site
) -> None:
    saved = (tmp_path / ".deepdeck" / "league-session.json").read_text(encoding="utf-8")
    if os.name == "nt":
        assert "private-session-token" not in saved
    assert load_private_json(tmp_path, "league-session.json")["user"]["id"] == USER_ID
    signed_in = league_account.sign_in(tmp_path, "player", "test-password", create_agent_key=True)
    assert signed_in["valid"] is True and signed_in["agentKeyConfigured"] is True
    assert "private-session-token" not in json.dumps(signed_in)
    assert "ddl_agent_" not in json.dumps(signed_in)
    assert "test-password" not in saved
    os.environ["DEEPDECK_API_KEY"] = "older-env-value"
    assert load_api_key(tmp_path)
    assert os.environ["DEEPDECK_API_KEY"] == "ddl_agent_test_private_token_123456"
    assert secrets_path(tmp_path).is_file()


def test_publish_preserves_local_identity_zones_tags_and_confirms_server_version(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    published = deck_sync.publish_deck(tmp_path, deck["id"])
    assert published["id"] == deck["id"]
    assert published["syncStatus"]["publishedVersionId"] == VERSION_ID
    assert published["syncStatus"]["needsPublishing"] is False
    remote = site.workspaces["workspace-1"]
    assert remote["state"]["cards"][0]["tags"] == ["mana-source"]
    assert remote["state"]["cards"][0]["isSideboard"] is False
    assert remote["state"]["deepdeckLearner"]["localDeckId"] == deck["id"]
    assert deck_sync.published_deck_version(tmp_path, deck["id"]) == VERSION_ID
    assert (tmp_path / ".deepdeck" / "decks" / f"{VERSION_ID}.json").is_file()
    changed = deck_workshop.update_deck(tmp_path, deck["id"], {"name": "Updated Tempo"})
    assert changed["syncStatus"]["needsPublishing"] is True
    with pytest.raises(ValueError, match="Publish the current"):
        deck_sync.published_deck_version(tmp_path, deck["id"])


def test_import_reuses_existing_local_identity(tmp_path: Path, site: Site) -> None:
    deck = _deck(tmp_path)
    published = deck_sync.publish_deck(tmp_path, deck["id"])
    imported = deck_sync.import_server_workspace(tmp_path, "workspace-1")
    assert imported["id"] == published["id"]
    assert len(deck_workshop.list_decks(tmp_path)) == 1
    assert imported["syncStatus"]["needsPublishing"] is False


def test_forking_a_published_snapshot_never_reuses_its_site_draft_binding(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    deck_sync.publish_deck(tmp_path, deck["id"])
    fork = deck_workshop.fork_downloaded_deck(tmp_path, VERSION_ID)
    assert fork["id"] != deck["id"]
    assert fork["syncStatus"]["linked"] is False
    assert "sync" not in fork
    synced = deck_sync.sync_deck(tmp_path, fork["id"])
    assert synced["sync"]["workspaceId"] != "workspace-1"
    assert len(site.workspaces) == 2


def test_deployment_maps_all_published_decks_without_modifying_local_agent(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    policy = create_agent(
        tmp_path, {"name": "Tempo", "format": "legacy", "deckVersionIds": [deck["id"]]}
    )
    directory = tmp_path / ".deepdeck" / "agents" / policy["id"]
    original = (directory / "agent.json").read_bytes()
    source = (directory / "agent.py").read_bytes()
    manager = JobManager(tmp_path)
    payload = {
        "model_id": policy["id"],
        "competition_version_id": "competition-1",
        "deck_version_ids": [deck["id"]],
        "continuous": True,
    }
    with pytest.raises(JobValidationError, match="Publish the current"):
        manager._matchmaking_command(payload)
    deck_sync.publish_deck(tmp_path, deck["id"])
    argv, _, _ = manager._matchmaking_command(payload)
    assert argv[argv.index("--deck-version-id") + 1] == VERSION_ID
    mapping_path = Path(argv[argv.index("--league-deck-id-map") + 1])
    assert json.loads(mapping_path.read_text()) == {deck["id"]: VERSION_ID}
    runtime_agent, config = _agent_and_config(parser().parse_args(argv[3:]))
    assert runtime_agent is not None
    assert config.decks.deck_ids == (VERSION_ID,)
    assert (directory / "agent.json").read_bytes() == original
    assert (directory / "agent.py").read_bytes() == source
    assert list_agents(tmp_path)[0]["decks"][0]["syncStatus"]["needsPublishing"] is False
    deck_workshop.update_deck(tmp_path, deck["id"], {"name": "Updated"})
    assert list_agents(tmp_path)[0]["decks"][0]["name"] == "Updated"
    assert list_agents(tmp_path)[0]["decks"][0]["syncStatus"]["needsPublishing"] is True


def test_sending_one_deck_never_requires_the_agents_other_unpublished_decks(
    tmp_path: Path, site: Site
) -> None:
    """Regression: a League send checked every deck its agent masters and named an
    unrelated unpublished deck ("Publish the current version of Mono blue mill...")."""
    chosen = _deck(tmp_path)
    other = deck_workshop.create_deck(
        tmp_path,
        {
            "name": "Mono blue mill",
            "format": "legacy",
            "cards": [{"name": "Island", "quantity": 60, "section": "main"}],
        },
    )
    policy = create_agent(
        tmp_path,
        {"name": "Pilot", "format": "legacy", "deckVersionIds": [other["id"], chosen["id"]]},
    )
    deck_sync.publish_deck(tmp_path, chosen["id"])
    manager = JobManager(tmp_path)
    payload = {
        "model_id": policy["id"],
        "competition_version_id": "competition-1",
        "deck_version_ids": [chosen["id"]],
        "continuous": True,
    }
    argv, _, _ = manager._matchmaking_command(payload)
    assert argv[argv.index("--deck-version-id") + 1] == VERSION_ID
    mapping_path = Path(argv[argv.index("--league-deck-id-map") + 1])
    # The unpublished deck is not advertised; the worker still loads the agent.
    assert json.loads(mapping_path.read_text()) == {chosen["id"]: VERSION_ID}
    _, config = _agent_and_config(parser().parse_args(argv[3:]))
    assert config.decks.deck_ids == (VERSION_ID,)
    assert deck_sync.league_deck_bindings(
        tmp_path, [other["id"], chosen["id"]], [chosen["id"]]
    ) == {chosen["id"]: VERSION_ID}
    # Sending the unpublished deck itself names that deck.
    with pytest.raises(JobValidationError, match="Mono blue mill"):
        manager._matchmaking_command({**payload, "deck_version_ids": [other["id"]]})


def test_league_playbook_variant_reaches_the_worker_with_each_local_deck(
    tmp_path: Path, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    import deepdeck_examples.run as run

    deck = _deck(tmp_path)
    policy = create_agent(
        tmp_path, {"name": "Tempo", "format": "legacy", "deckVersionIds": [deck["id"]]}
    )
    deck_sync.publish_deck(tmp_path, deck["id"])
    manager = JobManager(tmp_path)
    monkeypatch.setattr(
        manager, "_cached_playtest_deck", lambda key, fmt: (f"{key} · legacy · r1", [{"id": "c"}])
    )
    payload = {
        "model_id": policy["id"],
        "competition_version_id": "competition-1",
        "deck_version_ids": [deck["id"]],
        "playbook": "v2",
    }
    argv, label, _ = manager._matchmaking_command(payload)
    assert label.endswith(" · Playbook v2 · Deep Deck League")
    spec_path = Path(argv[argv.index("--league-playbook-spec") + 1])
    spec = json.loads(spec_path.read_text())
    assert spec["variant"] == "v2" and spec["root"] == str(tmp_path)
    assert [item["id"] for item in spec["decks"]] == [deck["id"]]
    compiled: list[str] = []

    def ensure(root, deck_id, name, cards, log=None):
        compiled.append(deck_id)
        return {"folder": str(root / "playbooks" / deck_id), "compiled": True}

    folders, cast_equity = run._league_playbooks(spec_path, ensure)
    assert compiled == [deck["id"]] and cast_equity is True
    assert folders == [tmp_path / "playbooks" / deck["id"]]
    seen: dict = {}
    original = run.load_programmatic_agent

    def load(path, **options):
        seen.update(options)
        return original(path)

    monkeypatch.setattr(run, "load_programmatic_agent", load)
    monkeypatch.setattr(run, "_league_playbooks", lambda path: (folders, True))
    run._agent_and_config(parser().parse_args(argv[3:]))
    assert seen == {"shared_playbooks": folders, "cast_equity": True, "net_planner": False}
    plain, _, _ = manager._matchmaking_command({**payload, "playbook": None})
    assert "--league-playbook-spec" not in plain


def test_league_runs_playbook_v31_as_the_net_search_around_playbook_v2(
    tmp_path: Path, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    import deepdeck_examples.run as run

    deck = _deck(tmp_path)
    policy = create_agent(
        tmp_path, {"name": "Tempo", "format": "legacy", "deckVersionIds": [deck["id"]]}
    )
    deck_sync.publish_deck(tmp_path, deck["id"])
    manager = JobManager(tmp_path)
    monkeypatch.setattr(
        manager, "_cached_playtest_deck", lambda key, fmt: (f"{key} · legacy · r1", [{"id": "c"}])
    )
    payload = {
        "model_id": policy["id"],
        "competition_version_id": "competition-1",
        "deck_version_ids": [deck["id"]],
        "playbook": "v3.1",
    }
    argv, label, _ = manager._matchmaking_command(payload)
    assert label.endswith(" · Playbook v3.1 · Deep Deck League")
    spec_path = Path(argv[argv.index("--league-playbook-spec") + 1])
    assert json.loads(spec_path.read_text())["variant"] == "v3.1"

    def ensure(root, deck_id, name, cards, log=None):
        return {"folder": str(root / "playbooks" / deck_id), "compiled": True}

    folders, cast_equity = run._league_playbooks(spec_path, ensure)
    assert cast_equity is True and run._league_net_planner(spec_path) == "v3.1"
    seen: dict = {}
    original = run.load_programmatic_agent

    def load(path, **options):
        seen.update(options)
        return original(path)

    monkeypatch.setattr(run, "load_programmatic_agent", load)
    monkeypatch.setattr(run, "_league_playbooks", lambda path: (folders, True))
    run._agent_and_config(parser().parse_args(argv[3:]))
    assert seen == {"shared_playbooks": folders, "cast_equity": True, "net_planner": "v3.1"}


def test_prepare_league_activates_owned_selected_decks_but_never_replaces_slots(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    deck_sync.publish_deck(tmp_path, deck["id"])
    site.ai_pool["items"] = [{"deckId": "deck-1", "deckVersionId": VERSION_ID, "selected": False}]
    prepared = deck_sync.prepare_league_decks(tmp_path, [deck["id"]])
    assert prepared["deckVersionIds"] == [VERSION_ID]
    assert site.ai_pool["items"][0]["selected"] is True
    site.capacity_full = True
    site.ai_pool["items"][0]["selected"] = False
    with pytest.raises(league_account.LeagueAccountError, match="places are occupied"):
        deck_sync.prepare_league_decks(tmp_path, [deck["id"]])
    assert site.ai_pool["items"][0]["selected"] is False


def test_a_deck_is_published_and_prepared_with_the_api_key_alone(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    league_account.sign_out(tmp_path)
    site.auth.clear()
    monkeypatch.setattr(league_account, "_key_owners", {})
    monkeypatch.setenv("DEEPDECK_API_KEY", ACCOUNT_KEY)
    deck = _deck(tmp_path)
    deck_sync.publish_deck(tmp_path, deck["id"])
    # The League keeps AI deck places to a website sign-in: they are left as they are.
    prepared = deck_sync.prepare_league_decks(tmp_path, [deck["id"]])
    assert prepared["deckVersionIds"] == [VERSION_ID]
    assert prepared["slotManagementAvailable"] is False
    assert set(site.auth) == {"apiKey"}


def test_production_deployment_does_not_require_a_staging_only_ai_slots_api(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    deck_sync.publish_deck(tmp_path, deck["id"])
    site.capabilities = ["league", "decks.edit", "mcp"]
    prepared = deck_sync.prepare_league_decks(tmp_path, [deck["id"]])
    assert prepared["deckVersionIds"] == [VERSION_ID]
    assert prepared["slotManagementAvailable"] is False
    assert all(not path.startswith("me/ai-decks") for _, path in site.calls)


def test_sync_detects_site_conflict_and_keeps_both_versions_on_forced_replace(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, deck["id"])
    site.workspaces["workspace-1"]["name"] = "Changed on site"
    before = deepcopy(site.workspaces["workspace-1"])
    with pytest.raises(deck_sync.DeckSyncConflict, match="site draft changed"):
        deck_sync.sync_deck(tmp_path, deck["id"])
    assert site.workspaces["workspace-1"] == before
    deck_sync.sync_deck(tmp_path, deck["id"], force=True)
    assert site.workspaces["workspace-1"]["name"] == "Local Tempo"
    backup = next((tmp_path / ".deepdeck" / "deck-workspaces" / "remote-backups").rglob("*.json"))
    assert json.loads(backup.read_text())["name"] == "Changed on site"


def test_lost_create_response_is_recovered_without_duplicate_site_decks(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    site.unknown_create = True
    with pytest.raises(league_account.LeagueAccountError):
        deck_sync.sync_deck(tmp_path, deck["id"])
    assert len(site.workspaces) == 1
    recovered = deck_sync.sync_deck(tmp_path, deck["id"])
    assert recovered["sync"]["workspaceId"] == "workspace-1"
    assert len(site.workspaces) == 1


def test_pull_protects_local_changes_and_preserves_site_cohesion(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    deck_sync.publish_deck(tmp_path, deck["id"])
    site.workspaces["workspace-1"]["state"]["cohesion"] = {
        "strategies": [{"id": "tempo", "label": "Tempo"}]
    }
    deck_workshop.update_deck(tmp_path, deck["id"], {"name": "Unsent local change"})
    with pytest.raises(deck_sync.DeckSyncConflict, match="local changes"):
        deck_sync.import_server_workspace(tmp_path, "workspace-1", deck_id=deck["id"])
    pulled = deck_sync.import_server_workspace(
        tmp_path, "workspace-1", deck_id=deck["id"], discard_local=True
    )
    assert pulled["serverState"]["cohesion"]["strategies"][0]["id"] == "tempo"
    assert list(
        (tmp_path / ".deepdeck" / "deck-workspaces" / "revisions" / deck["id"]).glob("*.json")
    )


def test_offline_sync_retains_local_data_and_account_session(tmp_path: Path, site: Site) -> None:
    deck = _deck(tmp_path)
    site.offline = True
    with pytest.raises(league_account.LeagueAccountError, match="unavailable"):
        deck_sync.sync_deck(tmp_path, deck["id"])
    assert deck_workshop.find_deck(tmp_path, deck["id"])["name"] == "Local Tempo"
    assert league_account.account_status(tmp_path)["valid"] is None
    assert load_private_json(tmp_path, "league-session.json")


def test_session_is_not_forwarded_to_another_server(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPDECK_PLATFORM_URL", "https://different.test/api/v1")
    before = len(site.calls)
    assert league_account.account_status(tmp_path)["valid"] is False
    assert len(site.calls) == before


def test_sync_and_sign_in_routes_require_the_local_session_token(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("DEEPDECK_API_KEY", raising=False)
    client = TestClient(create_app(tmp_path))
    assert (
        client.post(
            "/api/v1/league-account/login", json={"identity": "x", "password": "x"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/deck-workshop/decks/localdeck-123456789abc/publish", json={}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/league-account").json()["configured"] is False
    assert (
        client.post("/api/v1/league-decks/prepare", json={"deckVersionIds": ["one"]}).status_code
        == 403
    )


def _site_deck(site: Site, workspace_id: str, name: str, game_format: str = "legacy") -> None:
    site.workspaces[workspace_id] = {
        "id": workspace_id,
        "name": name,
        "description": "",
        "deckId": f"deck-{workspace_id}",
        "hasUnpublishedChanges": True,
        "state": {
            "format": game_format,
            "cards": [{"id": "e1", "name": "Island", "quantity": 60, "scryfallId": "island"}],
        },
    }


def test_sync_all_plans_both_directions_and_applies_only_confirmed_items(
    tmp_path: Path, site: Site
) -> None:
    linked = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, linked["id"])  # workspace-1, in sync
    local_only = deck_workshop.create_deck(tmp_path, {"name": "Local Only", "format": "legacy"})
    _site_deck(site, "site-only", "Site Only", "Legacy")
    calls = len(site.calls)
    plan = deck_sync.plan_sync_all(tmp_path)
    assert all(method == "GET" for method, _ in site.calls[calls:])
    actions = {item["key"]: item["action"] for item in plan["items"]}
    assert actions == {
        linked["id"]: "unchanged",
        local_only["id"]: "toLeague",
        "site-only": "toLocal",
    }

    # Both sides change the linked deck: a conflict, skipped without a choice.
    deck_workshop.update_deck(tmp_path, linked["id"], {"name": "Changed here"})
    site.workspaces["workspace-1"]["name"] = "Changed there"
    plan = deck_sync.plan_sync_all(tmp_path)
    expected = {item["key"]: item["action"] for item in plan["items"]}
    assert expected[linked["id"]] == "conflict" and plan["counts"]["conflict"] == 1
    report = deck_sync.apply_sync_all(tmp_path, {}, expected)
    assert [item["name"] for item in report["toLocal"]] == ["Site Only"]
    assert [item["name"] for item in report["toLeague"]] == ["Local Only"]
    assert report["skipped"][0]["key"] == linked["id"]
    assert site.workspaces["workspace-1"]["name"] == "Changed there"
    imported = next(d for d in deck_workshop.list_decks(tmp_path) if d["name"] == "Site Only")
    assert imported["format"] == "legacy"  # "Legacy" on the site

    # The player keeps the site copy; an item missing from the confirmed summary is not applied.
    plan = deck_sync.plan_sync_all(tmp_path)
    expected = {item["key"]: item["action"] for item in plan["items"]}
    report = deck_sync.apply_sync_all(tmp_path, {linked["id"]: "league"}, expected)
    assert [item["key"] for item in report["toLocal"]] == [linked["id"]]
    assert deck_workshop.find_deck(tmp_path, linked["id"])["name"] == "Changed there"
    assert deck_sync.plan_sync_all(tmp_path)["counts"]["unchanged"] == 3
    deck_workshop.update_deck(tmp_path, local_only["id"], {"name": "Again"})
    report = deck_sync.apply_sync_all(tmp_path, {}, {})
    assert report["toLeague"] == [] and report["skipped"][0]["key"] == local_only["id"]


def test_sync_all_leaves_unchecked_decks_alone_until_checked_again(
    tmp_path: Path, site: Site
) -> None:
    local = deck_workshop.create_deck(tmp_path, {"name": "Local Only", "format": "legacy"})
    _site_deck(site, "site-only", "Site Only")
    deck_sync.set_sync_excluded(tmp_path, ["site-only", local["id"]], True)
    plan = deck_sync.plan_sync_all(tmp_path)
    assert all(item["excluded"] for item in plan["items"])
    # Left alone even if a page confirms them.
    expected = {item["key"]: item["action"] for item in plan["items"]}
    report = deck_sync.apply_sync_all(tmp_path, {}, expected)
    assert report["toLocal"] == [] and report["toLeague"] == [] and len(report["skipped"]) == 2

    deck_sync.set_sync_excluded(tmp_path, [local["id"]], False)
    report = deck_sync.apply_sync_all(tmp_path, {}, expected)
    assert [item["name"] for item in report["toLeague"]] == ["Local Only"]
    # A copy made here another way keeps the choice of its site deck.
    imported = deck_sync.import_server_workspace(tmp_path, "site-only")
    items = {item["key"]: item for item in deck_sync.plan_sync_all(tmp_path)["items"]}
    assert items[imported["id"]]["excluded"] is True and items[local["id"]]["excluded"] is False


def test_the_unchecked_decks_route_checks_its_input(tmp_path: Path, monkeypatch) -> None:
    client = TestClient(create_app(tmp_path))
    route = "/api/v1/deck-workshop/sync-all/excluded"
    assert client.put(route, json={"ids": ["one"], "excluded": True}).status_code == 403
    headers = _token(client)
    assert client.put(route, json={"ids": "one"}, headers=headers).status_code == 422
    saved = client.put(route, json={"ids": ["one"], "excluded": True}, headers=headers)
    assert saved.json() == {"ids": ["one"]}


def test_bulk_delete_keeps_decks_in_use_and_backs_up_the_rest(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPDECK_API_KEY", "test-token")
    monkeypatch.setattr(deck_workshop, "_scryfall_card", lambda name: {"id": "x", "name": name})
    free = deck_workshop.create_deck(tmp_path, {"name": "Free", "format": "legacy"})
    mastered = deck_workshop.create_deck(tmp_path, {"name": "Mastered", "format": "legacy"})
    create_agent(
        tmp_path, {"name": "Pilot", "format": "legacy", "deckVersionIds": [mastered["id"]]}
    )
    client = TestClient(create_app(tmp_path))
    token = client.get("/api/v1/session").json().get("token", "")
    result = client.post(
        "/api/v1/deck-workshop/decks/delete",
        json={"deckIds": [free["id"], mastered["id"]]},
        headers={"X-DeepDeck-Token": token},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert [item["id"] for item in body["deleted"]] == [free["id"]]
    assert body["refused"][0]["id"] == mastered["id"] and "Pilot" in body["refused"][0]["reason"]
    assert [d["id"] for d in deck_workshop.list_decks(tmp_path)] == [mastered["id"]]
    backup = tmp_path / ".deepdeck" / "deck-workspaces" / "revisions" / free["id"]
    assert json.loads(next(backup.glob("deleted-*.json")).read_text())["name"] == "Free"


def test_deck_list_marks_every_legacy_deck_for_the_playbook(tmp_path: Path, monkeypatch) -> None:
    from deepdeck_learner.catalogs import downloaded_decks

    monkeypatch.setattr(deck_workshop, "_scryfall_card", lambda name: {"id": "x", "name": name})
    legacy = deck_workshop.create_deck(tmp_path, {"name": "Legacy", "format": "legacy"})
    deck_workshop.create_deck(tmp_path, {"name": "Commander", "format": "commander"})
    markers = {d["name"]: d["playbook"] for d in downloaded_decks(tmp_path)}
    assert markers == {
        "Legacy": {"offered": True, "compiled": False},
        "Commander": {"offered": True, "compiled": False},
    }
    folder = tmp_path / ".deepdeck" / "playbooks" / legacy["id"]
    folder.mkdir(parents=True)
    (folder / f"{legacy['id']}__generic.json").write_text("{}")
    assert {d["name"]: d["playbook"] for d in downloaded_decks(tmp_path)}["Legacy"]["compiled"]


def _token(client: TestClient) -> dict[str, str]:
    return {"X-DeepDeck-Token": client.get("/api/v1/session").json().get("token", "")}


def test_deck_sync_uses_the_account_api_key_and_keeps_the_owner_binding(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    deck = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, deck["id"])  # linked through the website session
    monkeypatch.setattr(league_account, "_key_owners", {})
    monkeypatch.setenv("DEEPDECK_API_KEY", ACCOUNT_KEY)
    site.auth.clear()
    before = len(site.calls)
    deck_workshop.update_deck(tmp_path, deck["id"], {"name": "Key Tempo"})
    synced = deck_sync.publish_deck(tmp_path, deck["id"])
    assert synced["sync"]["ownerId"] == USER_ID
    assert site.workspaces["workspace-1"]["name"] == "Key Tempo"
    assert set(site.auth) == {"apiKey"}
    assert deck_sync.plan_sync_all(tmp_path)["counts"]["unchanged"] == 1
    assert [w["id"] for w in deck_sync.list_server_workspaces(tmp_path)] == ["workspace-1"]
    # The key's owner is looked up once, not on every deck.
    assert site.calls[before:].count(("GET", "me")) == 1


def test_key_alone_syncs_and_a_refused_key_falls_back_to_the_website_session(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    monkeypatch.setattr(league_account, "_key_owners", {})
    monkeypatch.setenv("DEEPDECK_API_KEY", ACCOUNT_KEY)
    site.key_accepted = False  # A League release without key-based deck sync.
    deck = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, deck["id"])
    assert site.auth[-1] == "session"
    league_account.sign_out(tmp_path)
    with pytest.raises(league_account.LeagueAuthenticationError):
        deck_sync.list_server_workspaces(tmp_path)
    site.key_accepted = True
    assert deck_sync.list_server_workspaces(tmp_path)[0]["id"] == "workspace-1"
    assert site.auth[-1] == "apiKey"


def test_bulk_delete_can_delete_site_drafts_and_reports_each_deck(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    monkeypatch.setattr(league_account, "_key_owners", {})
    monkeypatch.setenv("DEEPDECK_API_KEY", ACCOUNT_KEY)
    draft = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, draft["id"])
    published = deck_workshop.create_deck(tmp_path, {"name": "Published", "format": "legacy"})
    deck_sync.publish_deck(tmp_path, published["id"])
    local = deck_workshop.create_deck(tmp_path, {"name": "Local", "format": "legacy"})
    kept_locally = deck_workshop.create_deck(tmp_path, {"name": "Kept", "format": "legacy"})
    deck_sync.sync_deck(tmp_path, kept_locally["id"])
    client = TestClient(create_app(tmp_path))

    # Without the choice, the site is never called and every site draft stays.
    before = len(site.calls)
    body = client.post(
        "/api/v1/deck-workshop/decks/delete",
        json={"deckIds": [kept_locally["id"]]},
        headers=_token(client),
    ).json()
    assert body["deleted"][0]["id"] == kept_locally["id"] and "site" not in body["deleted"][0]
    assert not any(method == "DELETE" for method, _ in site.calls[before:])
    assert "workspace-3" in site.workspaces

    result = client.post(
        "/api/v1/deck-workshop/decks/delete",
        json={"deckIds": [draft["id"], published["id"], local["id"]], "deleteSiteDrafts": True},
        headers=_token(client),
    )
    assert result.status_code == 200, result.text
    sites = {item["id"]: item["site"] for item in result.json()["deleted"]}
    assert sites[draft["id"]] == {"status": "deleted"}
    assert sites[published["id"]]["status"] == "kept"
    assert "published" in sites[published["id"]]["reason"]
    assert sites[local["id"]]["status"] == "notLinked"
    assert deck_workshop.list_decks(tmp_path) == []
    assert set(site.workspaces) == {"workspace-2", "workspace-3"}


def test_a_failed_site_delete_never_blocks_the_local_delete(
    tmp_path: Path, site: Site, monkeypatch
) -> None:
    deck = _deck(tmp_path)
    deck_sync.sync_deck(tmp_path, deck["id"])  # website session only (no account key)
    client = TestClient(create_app(tmp_path))
    site.offline = True
    result = client.post(
        "/api/v1/deck-workshop/decks/delete",
        json={"deckIds": [deck["id"]], "deleteSiteDrafts": True},
        headers=_token(client),
    ).json()
    assert result["deleted"][0]["site"]["status"] == "failed"
    assert "unavailable" in result["deleted"][0]["site"]["reason"]
    assert deck_workshop.list_decks(tmp_path) == []


def test_the_site_copy_is_read_for_a_conflict_without_changing_either_side(
    tmp_path: Path, site: Site
) -> None:
    deck = _deck(tmp_path)
    with pytest.raises(league_account.LeagueAccountError, match="no copy on the site"):
        deck_sync.site_copy(tmp_path, deck["id"])
    deck_sync.sync_deck(tmp_path, deck["id"])
    remote = site.workspaces["workspace-1"]
    remote["name"] = "Changed on site"
    remote["state"]["cards"][0]["quantity"] = 7
    before, local = deepcopy(remote), deck_workshop.find_deck(tmp_path, deck["id"])
    client = TestClient(create_app(tmp_path))
    copy = client.get(f"/api/v1/deck-workshop/decks/{deck['id']}/site-copy").json()
    assert copy["name"] == "Changed on site" and copy["format"] == local["format"]
    assert copy["cards"][0]["quantity"] == 7
    assert copy["cards"][0]["section"] == local["cards"][0]["section"]
    assert site.workspaces["workspace-1"] == before
    assert deck_workshop.find_deck(tmp_path, deck["id"]) == local


def test_an_open_site_deck_syncs_and_an_unsupported_format_names_open(
    tmp_path: Path, site: Site
) -> None:
    _site_deck(site, "open-1", "Teaching deck", "open")
    _site_deck(site, "vintage-1", "Old list", "vintage")

    items = {item["key"]: item for item in deck_sync.plan_sync_all(tmp_path)["items"]}

    assert (items["open-1"]["action"], items["open-1"]["format"]) == ("toLocal", "open")
    assert items["vintage-1"]["action"] == "skip"
    assert "Legacy, Commander and Open" in items["vintage-1"]["reason"]
