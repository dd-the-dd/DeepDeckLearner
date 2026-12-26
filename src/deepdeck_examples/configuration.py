from __future__ import annotations

import os

from deepdeck_agent import AgentConfig, DeckPolicy, PlaySpeed

from deepdeck_learner.formats import engine_mode


def _repository_commit() -> str:
    return os.getenv("DEEPDECK_AGENT_COMMIT", "local-worktree").strip() or "local-worktree"


def random_config() -> AgentConfig:
    return AgentConfig(
        agent_id=os.getenv("DEEPDECK_AGENT_ID", "com.deepdeckleague.example.random").strip(),
        name="Public random baseline",
        version=os.getenv("DEEPDECK_AGENT_VERSION", "0.1.0").strip(),
        author="Deep Deck League",
        description="Samples one legal action with a reproducible pseudo-random generator.",
        formats=("legacy", "commander"),
        decks=DeckPolicy.all(),
        speeds=(PlaySpeed.MS_100, PlaySpeed.SECOND_1, PlaySpeed.SECONDS_10),
        repository_url="https://github.com/dd-the-dd/DeepDeckLearner",
        repository_commit=_repository_commit(),
    )


def forge_reference_config(profile: str = "balanced") -> AgentConfig:
    normalized = profile.strip().casefold()
    if normalized not in {"cautious", "balanced", "aggressive"}:
        raise ValueError("Forge reference profile must be cautious, balanced, or aggressive")
    return AgentConfig(
        agent_id=os.getenv(
            "DEEPDECK_AGENT_ID", f"com.deepdeckleague.example.forge-reference-{normalized}"
        ).strip(),
        name=f"Forge-style reference ({normalized})",
        version=os.getenv("DEEPDECK_AGENT_VERSION", "0.1.0").strip(),
        author="Deep Deck League",
        description=(
            "Independent MIT heuristic reference inspired by Forge's programmatic AI "
            "architecture; contains no Forge GPL source code."
        ),
        formats=("legacy", "commander"),
        agent_type="rules_engine",
        decks=DeckPolicy.all(),
        speeds=(PlaySpeed.MS_100, PlaySpeed.SECOND_1, PlaySpeed.SECONDS_10),
        repository_url="https://github.com/dd-the-dd/DeepDeckLearner",
        repository_commit=_repository_commit(),
    )


def programmatic_config(policy: dict[str, object]) -> AgentConfig:
    game_format = str(policy.get("format", "legacy"))
    raw_deck_ids = policy.get("deckVersionIds", [])
    if not isinstance(raw_deck_ids, list):
        raise ValueError("A programmatic agent must declare deckVersionIds as a list")
    deck_ids = tuple(str(value) for value in raw_deck_ids if str(value))
    if not deck_ids:
        raise ValueError("A programmatic agent must declare at least one deck version id")
    raw_revision = policy.get("revision", 1)
    revision = raw_revision if isinstance(raw_revision, int) else 1
    return AgentConfig(
        agent_id=str(policy.get("id", "com.deepdeckleague.local.programmatic")),
        name=str(policy.get("name", "Local programmatic agent")),
        version=f"0.1.{revision}",
        author="Local DeepDeckLearner user",
        description=str(policy.get("description", "Deterministic deck-specific agent.")),
        formats=(engine_mode(game_format),),
        agent_type="rules_engine",
        decks=DeckPolicy.one_of(*deck_ids),
        speeds=(PlaySpeed.MS_100, PlaySpeed.SECOND_1, PlaySpeed.SECONDS_10),
        repository_url="https://github.com/dd-the-dd/DeepDeckLearner",
        repository_commit=_repository_commit(),
    )


def alexios_config() -> AgentConfig:
    deck_id = os.getenv("ALEXIOS_DECK_ID", "alexios").strip() or "alexios"
    return AgentConfig(
        agent_id=os.getenv("DEEPDECK_AGENT_ID", "com.deepdeckleague.example.alexios").strip(),
        name="Alexios fast equipment",
        version=os.getenv("DEEPDECK_AGENT_VERSION", "0.1.0").strip(),
        author="Deep Deck League",
        description="Transparent rule-based Alexios equipment and protection policy.",
        formats=("commander",),
        decks=DeckPolicy.only(deck_id),
        speeds=(PlaySpeed.MS_100, PlaySpeed.SECOND_1, PlaySpeed.SECONDS_10),
        repository_url="https://github.com/dd-the-dd/DeepDeckLearner",
        repository_commit=_repository_commit(),
    )


def deep_learning_config(version: str) -> AgentConfig:
    if version not in {"v11", "v12", "v13", "v15"}:
        raise ValueError("deep learning version must be v11, v12, v13 or v15")
    default_id = f"com.deepdeckleague.example.{version}"
    return AgentConfig(
        agent_id=os.getenv("DEEPDECK_AGENT_ID", default_id).strip(),
        name=f"Deep learning {version.upper()} example",
        version=os.getenv("DEEPDECK_AGENT_VERSION", "0.1.0").strip(),
        author="Deep Deck League",
        description={
            "v11": "Trainable V11 recurrent multiplayer policy example.",
            "v12": "Trainable V12 recurrent two-player zero-sum policy example.",
            "v13": "Trainable V13 structured world-model two-player policy.",
            "v15": "Trainable V15 typed-latent conditional planning policy.",
        }[version],
        formats=("legacy", "commander") if version == "v11" else ("legacy",),
        decks=DeckPolicy.all(),
        speeds=(PlaySpeed.SECOND_1, PlaySpeed.SECONDS_10),
        repository_url="https://github.com/dd-the-dd/DeepDeckLearner",
        repository_commit=_repository_commit(),
    )
