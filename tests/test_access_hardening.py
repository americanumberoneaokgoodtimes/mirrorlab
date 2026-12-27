"""Small access rules: API docs need the token, folder names match in any letter case, run ids match whole."""

import pytest

RUN_ID = "20260101T000000Z_aaaaaaaa"


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_api_docs_need_the_token_when_one_is_set(M, client, monkeypatch, path):
    monkeypatch.setattr(M, "API_TOKEN", "secret")
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-MirrorLab-Token": "secret"}).status_code == 200


def test_api_docs_and_the_page_are_open_without_a_token(M, client, monkeypatch):
    monkeypatch.setattr(M, "API_TOKEN", None)
    assert client.get("/openapi.json").status_code == 200
    monkeypatch.setattr(M, "API_TOKEN", "secret")
    assert client.get("/").status_code == 200  # the page itself must load so the token can be typed in


@pytest.mark.parametrize("folder", ["00_SOURCE", "_SCRATCH", "00_Source"])
def test_internal_folders_are_refused_in_any_letter_case(M, client, folder):
    target = M.RUNS_DIR / RUN_ID / folder
    target.mkdir(parents=True)
    (target / "x.txt").write_text("x")
    assert client.get(f"/api/runs/{RUN_ID}/{folder}/x.txt").status_code == 404


def test_a_run_id_with_a_trailing_newline_is_not_a_run_id(M, client):
    assert not M.RUN_ID_RE.match(RUN_ID + "\n")
    assert client.get(f"/api/runs/{RUN_ID}%0A/files").status_code == 400
