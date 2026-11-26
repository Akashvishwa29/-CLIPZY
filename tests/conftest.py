"""Keep generated YouTube Studio fixtures out of the running app's library."""
import pytest

from clipper import youtube_web
from clipper.youtube_review import StudioLibrary
from clipper.youtube_upload import UploadEngine


@pytest.fixture(autouse=True)
def temporary_youtube_studio(tmp_path, monkeypatch):
    library = StudioLibrary(tmp_path / "youtube-studio")
    monkeypatch.setattr(youtube_web, "library", library)
    monkeypatch.setattr(youtube_web, "uploads", UploadEngine(library, youtube_web.auth))
