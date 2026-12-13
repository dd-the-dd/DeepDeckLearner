from pathlib import Path

from deepdeck_learner import __version__, matchup_analysis


def test_source_digest_falls_back_to_version_without_sources(monkeypatch):
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda self: False if self.suffix == ".py" else real_is_file(self))
    frozen = matchup_analysis._source_digest()
    assert len(frozen) == 16
    assert frozen != matchup_analysis.CODE_VERSION
    assert __version__


def test_source_digest_uses_sources_when_present():
    assert matchup_analysis._source_digest() == matchup_analysis.CODE_VERSION
