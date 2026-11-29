"""The localhost API, end to end, with the simulated player and no audio device."""

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from jam.engine import Engine, Settings
from jam.web.server import JamServer


@pytest.fixture()
def server(tmp_path):
    engine = Engine(Settings(tempo=200), sim=True, no_audio=True,
                    calibration_path=tmp_path / "cal.json")
    engine.open()
    httpd = JamServer(("127.0.0.1", 0), engine)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", engine
    httpd.closing.set()
    httpd.shutdown()
    httpd.server_close()
    engine.close()


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=5) as r:
        return r.status, r.headers.get("Content-Type"), r.read()


def post(base, path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait_for(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_page_and_static_files(server):
    base, _ = server
    code, ctype, body = get(base, "/")
    assert code == 200 and "text/html" in ctype and b"fretboard" in body
    for f in ("app.js", "style.css"):
        assert get(base, "/" + f)[0] == 200
    with pytest.raises(urllib.error.HTTPError):
        get(base, "/../pyproject.toml")


def test_chart_and_options(server):
    base, _ = server
    chart = json.loads(get(base, "/api/chart")[2])
    assert [b["label"] for b in chart["bars"]][:2] == ["A7", "D7"]
    assert chart["chords"]["A7"]["scales"][0]["id"] == "mixolydian"
    assert chart["key_scales"][0]["name"] == "A blues scale"
    opts = json.loads(get(base, "/api/options")[2])
    assert "blues12" in [f["id"] for f in opts["forms"]]


def test_change_key_updates_chart(server):
    base, _ = server
    code, st = post(base, "/api/settings", {"key": "E", "form": "1625"})
    assert code == 200 and st["chart_version"] == 2
    chart = json.loads(get(base, "/api/chart")[2])
    assert [b["label"] for b in chart["bars"]] == ["Emaj7", "C#m7", "F#m7", "B7"]
    code, err = post(base, "/api/settings", {"form": "nope"})
    assert code == 400 and "No form" in err["error"]
    code, err = post(base, "/api/settings", {"tempo": 999})
    assert code == 400


def test_mixolydian_jam_shares_one_scale(server):
    base, _ = server
    code, _ = post(base, "/api/settings", {"key": "B", "form": "mixojam", "tempo": 120})
    assert code == 200
    chart = json.loads(get(base, "/api/chart")[2])
    assert [b["label"] for b in chart["bars"]] == ["B", "A", "B", "A"]
    assert chart["feel"] == "straight"
    tune = chart["key_scales"][0]
    assert tune["name"] == "B mixolydian"
    assert [n["name"] for n in tune["notes"]] == ["B", "C#", "D#", "E", "F#", "G#", "A"]
    for cid in ("B", "A"):
        first = chart["chords"][cid]["scales"][0]
        assert first["id"] == "mixolydian" and first["root"] == tune["root"]
    assert chart["chords"]["A"]["tone_names"] == ["A", "C#", "E"]


def test_take_lifecycle(server):
    base, engine = server
    code, st = post(base, "/api/start")
    assert code == 200 and st["mode"] == "countin"
    st = wait_for(lambda: (s := json.loads(get(base, "/api/state")[2]))["mode"] == "playing" and s)
    assert st["position"] is not None and st["band"]["level"] >= 0
    assert set(st["parts"]) == {"drums", "bass", "keys"}
    # Musical settings are locked while playing; sounds and volumes aren't.
    code, err = post(base, "/api/settings", {"key": "E"})
    assert code == 400 and "Stop the band" in err["error"]
    assert post(base, "/api/settings", {"keys_sound": "organ", "volumes": {"keys": 90}})[0] == 200
    assert post(base, "/api/push")[0] == 200
    assert post(base, "/api/layout")[0] == 200
    code, st = post(base, "/api/stop")
    assert st["mode"] == "ready"
    assert engine.scheduler is None  # audio closed, reopened on the next Start


def test_ending_finishes_the_take(server):
    base, _ = server
    post(base, "/api/settings", {"form": "vamp", "tempo": 240})
    post(base, "/api/start")
    wait_for(lambda: json.loads(get(base, "/api/state")[2])["mode"] == "playing")
    post(base, "/api/ending")
    st = wait_for(lambda: (s := json.loads(get(base, "/api/state")[2]))["mode"] == "ready" and s,
                  timeout=15)
    assert "end" in st["message"]


def test_event_stream(server):
    base, _ = server
    with urllib.request.urlopen(base + "/api/events", timeout=5) as r:
        assert "text/event-stream" in r.headers.get("Content-Type")
        line = r.readline().decode()
        assert line.startswith("data: ")
        assert "listener" in json.loads(line[6:])
