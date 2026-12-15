import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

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


class MemoryKeyring(KeyringBackend):
    """Stands in for Windows Credential Manager, so tests never read or write the real one."""
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if self.store.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


class MemoryRegistry:
    def __init__(self):
        self.keys: dict[str, str] = {}

    def set(self, path, value):
        self.keys[path] = value

    def get(self, path):
        return self.keys.get(path)

    def delete(self, path):
        return self.keys.pop(path, None) is not None


@pytest.fixture(autouse=True)
def isolated_local_data(tmp_path, monkeypatch):
    """Tests never touch the real %LOCALAPPDATA% or the registry (the browser helper's set-up)."""
    import companion.browser.install as helper_install
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    reg = MemoryRegistry()
    monkeypatch.setattr(helper_install, "REG", reg)
    return reg


@pytest.fixture(autouse=True)
def memory_keyring():
    previous = keyring.get_keyring()
    ring = MemoryKeyring()
    keyring.set_keyring(ring)
    yield ring
    keyring.set_keyring(previous)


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


@pytest.fixture(autouse=True)
def no_anthropic_calls(monkeypatch):
    """Tests never reach Anthropic: checking a key in Settings answers 'ok' without a network call."""
    import companion.brain.claude as claude
    monkeypatch.setattr(claude, "check_key", lambda key, **kw: "ok")
