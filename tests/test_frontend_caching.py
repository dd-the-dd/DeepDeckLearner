from pathlib import Path

from fastapi.testclient import TestClient

from deepdeck_learner.app import create_app


def _frontend(root: Path) -> Path:
    assets = root / "apps/learner-web/dist/assets"
    assets.mkdir(parents=True)
    (assets.parent / "index.html").write_text("<html>build</html>", encoding="utf-8")
    (assets / "index-Bx7_kQ2a.js").write_text("console.log(1)", encoding="utf-8")
    (assets / "strategy-graphs.html").write_text("<html>guide</html>", encoding="utf-8")
    return assets


def test_index_is_revalidated_so_a_rebuild_is_picked_up(tmp_path: Path) -> None:
    _frontend(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        for path in ("/", "/play"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"


def test_only_content_hashed_assets_are_cached_long_term(tmp_path: Path) -> None:
    _frontend(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        hashed = client.get("/assets/index-Bx7_kQ2a.js")
        assert hashed.status_code == 200
        assert hashed.headers["cache-control"] == "public, max-age=31536000, immutable"
        plain = client.get("/assets/strategy-graphs.html")
        assert plain.status_code == 200
        assert plain.headers["cache-control"] == "no-cache"
        # A chunk from an older build is a real 404, never the HTML page.
        missing = client.get("/assets/LocalPixiTable-oldHash1.js")
        assert missing.status_code == 404


def test_page_urls_load_the_app_without_shadowing_api_or_assets(tmp_path: Path) -> None:
    _frontend(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        for path in (
            "/play",
            "/decks/localdeck-1",
            "/agents/programmatic-a",
            "/competitions/c1/matches/job-9",
            "/replays/batch-1-0001",
            "/settings",
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            assert response.text == "<html>build</html>"
        assert client.get("/api/v1/health").json() == {"status": "ok"}
        for path in ("/api/v1/no-such-route", "/api", "/assets/missing-chunk-abcdefgh.js"):
            response = client.get(path)
            assert response.status_code == 404, path
            assert "build" not in response.text
