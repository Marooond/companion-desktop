import pytest

from companion.router import AppEntry, Catalog, Router

FAKE_APPS = [
    "Visual Studio Code", "Google Chrome", "Chrome Remote Desktop", "Microsoft Edge", "Spotify",
    "Discord", "Notepad", "Calculator", "File Explorer", "Settings", "Task Manager", "Word",
    "Excel", "Steam", "Terminal", "Snipping Tool", "Microsoft Teams",
]


@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path, monkeypatch):
    """Tests never touch the real %APPDATA% folder."""
    monkeypatch.setenv("COMPANION_HOME", str(tmp_path / "appdata"))
    return tmp_path / "appdata"


@pytest.fixture
def catalog():
    return Catalog.from_apps(
        [AppEntry(n, app_id=n.replace(" ", "")) for n in FAKE_APPS],
        layouts={"study", "work"},
        monitor_aliases={"laptop", "big screen"},
    )


@pytest.fixture
def router(catalog):
    return Router(catalog, threshold=0.85)
