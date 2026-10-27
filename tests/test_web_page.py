"""The drive page and the odd-design files it loads, served from a stand-in odd-design folder. The session never
starts, so no arm is touched."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session


def odd_design(folder: Path, built: bool = True) -> Path:
    """A stand-in odd-design checkout with a stylesheet, a component sheet, and, when `built`, two scripts."""
    files = {"src/css/index.css": "@import './components/estop.css';", "src/css/components/estop.css": ".odd-estop{}"}
    if built:
        files |= {"dist/js/enhance.js": "export * from './log.js';", "dist/js/log.js": "export const x = 1;"}
    files["package.json"] = '{"outside": true}'
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return folder


def page_client(tmp_path: Path, odd: Path | None) -> TestClient:
    return TestClient(make_app(Session(FakeArm(), Library(tmp_path / "moves")), odd_design=odd))


def test_the_root_serves_the_drive_page_and_its_script(tmp_path: Path) -> None:
    client = page_client(tmp_path, None)
    page = client.get("/")
    script = client.get("/static/drive.js")
    assert (page.status_code, page.headers["content-type"]) == (200, "text/html; charset=utf-8")
    assert '<script type="module" src="/static/drive.js"></script>' in page.text
    assert '<link rel="stylesheet" href="/odd-design/css/index.css">' in page.text
    assert script.status_code == 200
    assert 'from "/odd-design/js/enhance.js"' in script.text


def test_odd_design_css_and_built_scripts_are_served_and_nothing_else(tmp_path: Path) -> None:
    client = page_client(tmp_path, odd_design(tmp_path / "odd-design"))
    served = {
        path: client.get(path).text
        for path in ["/odd-design/css/index.css", "/odd-design/css/components/estop.css", "/odd-design/js/log.js"]
    }
    assert served == {
        "/odd-design/css/index.css": "@import './components/estop.css';",
        "/odd-design/css/components/estop.css": ".odd-estop{}",
        "/odd-design/js/log.js": "export const x = 1;",
    }
    assert client.get("/odd-design/package.json").status_code == 404
    # The test client folds a plain `..` away before the app sees it, so these are percent-encoded to reach the mount.
    assert client.get("/odd-design/js/log%2Ejs").text == "export const x = 1;"
    for escape in ("/odd-design/js/%2E%2E/%2E%2E/package.json", "/odd-design/js/..%2F..%2Fpackage.json"):
        response = client.get(escape)
        assert (response.status_code, "outside" in response.text) == (404, False)


def test_an_unbuilt_odd_design_logs_how_to_build_it(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    folder = odd_design(tmp_path / "odd-design", built=False)
    with caplog.at_level(logging.WARNING):
        client = page_client(tmp_path, folder)
    assert caplog.messages == [
        f"odd-design at {folder} is not built. Run `bun run build` in that folder, then restart this server."
    ]
    assert client.get("/odd-design/js/enhance.js").status_code == 404
    assert client.get("/").status_code == 200


def test_a_missing_odd_design_logs_where_it_looked(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    folder = tmp_path / "nowhere"
    with caplog.at_level(logging.WARNING):
        page_client(tmp_path, folder)
    assert caplog.messages == [
        f"No odd-design at {folder}. Pass --odd-design with the folder of an odd-design checkout."
    ]


def test_a_built_odd_design_logs_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        page_client(tmp_path, odd_design(tmp_path / "odd-design"))
    assert caplog.messages == []


def test_ranges_are_the_safety_layers_servo_ranges(tmp_path: Path) -> None:
    assert page_client(tmp_path, None).get("/api/ranges").json() == {
        "ranges": [[341, 3755], [1195, 2901], [1024, 3072], [683, 3413], [1024, 3072], [1024, 2731]]
    }
