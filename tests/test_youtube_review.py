"""Local drafts with an inert MP4 fixture. Real render coverage lives in both web suites."""
from fastapi.testclient import TestClient

from clipper import youtube_web
from clipper.web import app
from clipper.youtube_review import StudioLibrary


def test_local_review_editing_and_regeneration(tmp_path, monkeypatch):
    library = StudioLibrary(tmp_path / "studio")
    monkeypatch.setattr(youtube_web, "library", library)
    monkeypatch.setattr(youtube_web.auth, "request", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("Local draft contacted Google")))
    source = tmp_path / "original.mp4"
    source.write_bytes(b"fixture bytes")
    review_id = library.retain(source, {"duration": 30, "resolution": "720x1280"}, {
        "comparison": True, "labels": ["Source A", "Source B"], "theme": "vehicle_damage",
    }, "en")
    source.unlink()
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin, headers={"Origin": origin})
    url = f"/api/youtube/clips/{review_id}"

    assert client.get("/youtube").status_code == 200
    assert client.get("/api/youtube/clips").json()["clips"][0]["id"] == review_id
    assert client.get(url + "/video?download=true").content == b"fixture bytes"
    hindi = client.post(url + "/regenerate?language=hi").json()
    roman = client.post(url + "/regenerate?language=hinglish").json()
    assert "तुलना" in hindi["title"]
    assert "Do videos" in roman["title"]
    assert "Source A / Source B" in roman["description"]
    assert "official" not in str(hindi).lower()
    edited = {key: value for key, value in hindi.items() if key != "alternatives"}
    edited["title"] = "मेरा वीडियो"
    assert client.put(url, json=edited).json()["metadata"]["title"] == edited["title"]
    assert client.get(url).json()["metadata"] == edited
    assert client.put(url, json={**edited, "description": "क" * 2000}).status_code == 422
    assert client.put(url, json={**edited, "tags": ["a" * 499, "b"]}).status_code == 422
