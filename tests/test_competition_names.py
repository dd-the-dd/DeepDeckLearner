"""The AI entrants' characters: a country, one of its languages, and names in that language."""

from __future__ import annotations

import pytest

from deepdeck_learner.competition_name_data import COUNTRY_LANGUAGES, LANGUAGE_NAMES, NAMES
from deepdeck_learner.competition_names import _entries, entrant_persona


def test_every_country_speaks_a_language_the_lists_cover() -> None:
    spoken = {language for languages in COUNTRY_LANGUAGES.values() for language in languages}
    assert spoken == set(NAMES) == set(LANGUAGE_NAMES)


@pytest.mark.parametrize("language", sorted(NAMES))
def test_each_list_is_long_enough_without_repeats_and_translated(language: str) -> None:
    names = NAMES[language]
    for part, least in (("men", 8), ("women", 8), ("last", 6), ("nicknames", 10)):
        entries = _entries(str(names[part]))  # type: ignore[literal-required]
        assert len({native for native, _ in entries}) == len(entries) >= least, part
        assert all(native and english for native, english in entries)
    assert all("|" in entry for entry in names["nicknames"].split(","))
    if language in {"uk", "ja"}:
        # Another alphabet: the English form is always readable in Latin letters.
        for part in ("men", "women", "last"):
            assert all(english[0].isascii() for _, english in _entries(names[part]))  # type: ignore[literal-required]


def test_a_character_speaks_an_official_language_of_its_country() -> None:
    seen = set()
    for i in range(600):
        persona = entrant_persona(f"agent-{i}", None, "deck", set())
        code = next(k for k, name in LANGUAGE_NAMES.items() if name == persona["language"])
        assert code in COUNTRY_LANGUAGES[str(persona["country"])]
        names = NAMES[code]
        assert (persona["nickname"] in dict(_entries(names["nicknames"])))
        english = dict(_entries(names["nicknames"]))[str(persona["nickname"])]
        assert str(persona["englishName"]).endswith(f"“{english}”")
        seen.add((persona["country"], code))
    # Every language of a country with several is really drawn.
    assert seen == {(c, code) for c, codes in COUNTRY_LANGUAGES.items() for code in codes}


def test_a_large_field_never_repeats_a_name() -> None:
    taken: set[str] = set()
    names = []
    for i in range(400):
        persona = entrant_persona(f"agent-{i}", None, "deck", taken)
        names.append(persona["name"])
        taken.update((str(persona["nickname"]).casefold(), str(persona["name"]).casefold()))
    assert len(set(names)) == 400
