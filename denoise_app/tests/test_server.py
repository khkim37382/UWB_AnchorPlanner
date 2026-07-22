"""Tests for the interactive upload server.

A static check that the app page is assembled correctly, plus a live round-trip:
start the server on a free port, POST a synthetic scan to ``/api/denoise``, and
pull the cleaned / removed clouds back down as LAS.
"""
from __future__ import annotations

import io
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from denoise_app import server as srv
from denoise_app.denoise.io import read_cloud


def _las_bytes(xyz):
    import laspy

    buf = io.BytesIO()
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets = xyz.min(axis=0) if len(xyz) else [0.0, 0.0, 0.0]
    header.scales = [0.001, 0.001, 0.001]
    las = laspy.LasData(header)
    if len(xyz):
        las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    las.write(buf)
    return buf.getvalue()


def _scan_with_flyers(seed=0):
    rng = np.random.default_rng(seed)
    surface = np.column_stack([
        rng.uniform(0, 5, 3000), rng.uniform(0, 5, 3000), rng.normal(0, 0.005, 3000),
    ])
    flyers = np.column_stack([
        rng.uniform(0, 5, 90), rng.uniform(0, 5, 90), rng.uniform(0.4, 2.0, 90),
    ])
    return np.vstack([surface, flyers])


def _scan_with_ceiling(seed=0):
    """A dense wall plus a sparse ceiling at z≈3 — a ceiling to detect/protect."""
    rng = np.random.default_rng(seed)
    wall = np.column_stack([
        rng.normal(0, 0.003, 5000), rng.uniform(0, 4, 5000), rng.uniform(0, 3, 5000),
    ])
    ceiling = np.column_stack([
        rng.uniform(0, 4, 700), rng.uniform(0, 4, 700), 3.0 + rng.normal(0, 0.003, 700),
    ])
    return np.vstack([wall, ceiling])


# ------------------------------------------------------------- static page


def test_app_page_is_assembled():
    html = srv._page_html()
    assert html.startswith("<!doctype html>")
    # placeholders all substituted
    for token in ("__CSS__", "__IMPORTMAP__", "__RENDER_JS__", "__UPLOADER_JS__"):
        assert token not in html
    assert "renderDenoise" in html          # shared viewer present
    assert 'id="drop"' in html              # drop zone present
    assert "/api/denoise" in html           # upload wired to the endpoint
    assert 'id="floor"' in html             # floor-protection toggle present
    assert 'id="ceiling"' in html           # ceiling-protection toggle present


# ------------------------------------------------------------- live server


@pytest.fixture
def live_server():
    srv._Handler.state = srv._State()
    srv._Handler.page = srv._page_html().encode()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv._Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=2)


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()


def test_get_root_serves_the_app(live_server):
    status, body = _get(live_server + "/")
    assert status == 200
    assert b'id="drop"' in body


def test_post_denoise_then_download(live_server):
    xyz = _scan_with_flyers()
    req = urllib.request.Request(
        live_server + "/api/denoise?k=16&std=2.0",
        data=_las_bytes(xyz),
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    import json
    with urllib.request.urlopen(req, timeout=30) as r:
        payload = json.loads(r.read())

    assert payload["stats"]["raw"] == len(xyz)
    assert payload["stats"]["removed"] > 0
    assert payload["stats"]["clean"] + payload["stats"]["removed"] == len(xyz)
    assert payload["clean"] and payload["removed"]  # positions embedded

    # The cleaned + removed clouds are downloadable and are valid LAS.
    _, clean_las = _get(live_server + "/api/clean.las")
    _, removed_las = _get(live_server + "/api/removed.las")
    clean = read_cloud(clean_las)
    removed = read_cloud(removed_las)
    assert clean.xyz.shape[0] == payload["stats"]["clean"]
    assert removed.xyz.shape[0] == payload["stats"]["removed"]


def test_floor_param_toggles_protection(live_server):
    import json

    # A flat surface + flyers: the surface reads as a floor and gets protected.
    xyz = _scan_with_flyers()

    def post(query):
        req = urllib.request.Request(
            live_server + "/api/denoise?" + query,
            data=_las_bytes(xyz),
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    on = post("k=16&std=2.0&floor=1")
    off = post("k=16&std=2.0&floor=0")
    assert on["stats"]["floor"] > 0        # floor detected and protected
    assert off["stats"]["floor"] == 0      # protection turned off
    assert on["floor"]                      # floor positions embedded for the viewer
    assert on["stats"]["clean"] >= off["stats"]["clean"]


def test_ceiling_param_toggles_protection(live_server):
    import json

    # A wall + sparse ceiling; floor protection off so this is about the ceiling.
    xyz = _scan_with_ceiling()

    def post(query):
        req = urllib.request.Request(
            live_server + "/api/denoise?" + query,
            data=_las_bytes(xyz),
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    on = post("k=8&std=1.0&floor=0&ceiling=1")
    off = post("k=8&std=1.0&floor=0&ceiling=0")
    assert on["stats"]["ceiling"] > 0       # ceiling detected and protected
    assert off["stats"]["ceiling"] == 0     # protection turned off
    assert on["ceiling"]                     # ceiling positions embedded for the viewer
    assert on["stats"]["clean"] >= off["stats"]["clean"]


def test_download_before_upload_is_404(live_server):
    with pytest.raises(urllib.error.HTTPError) as ei:
        _get(live_server + "/api/clean.las")
    assert ei.value.code == 404


def test_empty_upload_is_rejected(live_server):
    req = urllib.request.Request(
        live_server + "/api/denoise", data=b"", method="POST",
        headers={"Content-Type": "application/octet-stream", "Content-Length": "0"},
    )
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=10)
    assert ei.value.code == 400


def test_garbage_upload_returns_error_not_crash(live_server):
    req = urllib.request.Request(
        live_server + "/api/denoise", data=b"not a las file at all",
        headers={"Content-Type": "application/octet-stream"}, method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=10)
    assert ei.value.code == 400
