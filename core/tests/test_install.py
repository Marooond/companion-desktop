"""Installing for this user: copies the app and makes shortcuts, only in the folders it's given."""

import pytest

from companion.install import InstallError, Places, install, uninstall


@pytest.fixture
def places(tmp_path):
    return Places(app_dir=tmp_path / "Programs" / "Companion", start_menu=tmp_path / "Start",
                  desktop=tmp_path / "Desktop")


@pytest.fixture
def built(tmp_path):
    exe = tmp_path / "build" / "companion-shell.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ not really an app")
    (exe.parent / "WebView2Loader.dll").write_bytes(b"MZ loader")
    return exe


def test_install_copies_and_makes_shortcuts(places, built, tmp_path):
    host = tmp_path / "build" / "companion-browser-host.exe"
    host.write_bytes(b"MZ host")
    out = install(places, built=built, host=host)
    assert places.exe.read_bytes() == built.read_bytes()
    assert (places.app_dir / "WebView2Loader.dll").exists()      # it won't start without it
    assert (places.app_dir / "companion-browser-host.exe").read_bytes() == b"MZ host"
    assert all(link.exists() for link in places.shortcuts())
    assert len(out) == 4
    uninstall(places)
    assert not places.app_dir.exists()


def test_without_the_browser_helper_it_still_installs_and_says_so(places, built, tmp_path):
    out = install(places, built=built, host=tmp_path / "nope.exe")
    assert places.exe.exists()
    assert any("browser helper isn't built" in line for line in out)


def test_start_menu_only(places, built):
    install(places, desktop=False, built=built)
    start, desk = places.shortcuts()
    assert start.exists() and not desk.exists()


def test_not_built_yet_says_how(places, tmp_path):
    with pytest.raises(InstallError, match="npm run build"):
        install(places, built=tmp_path / "missing.exe")


def test_uninstall_removes_only_what_it_added(places, built):
    install(places, built=built)
    keep = places.app_dir / "notes.txt"
    keep.write_text("not ours")
    uninstall(places)
    assert not places.exe.exists() and not any(link.exists() for link in places.shortcuts())
    assert not (places.app_dir / "WebView2Loader.dll").exists()
    assert keep.exists()                       # never deletes anything it didn't put there


def test_uninstall_when_nothing_installed(places):
    assert uninstall(places) == ["Nothing to remove."]


def test_missing_loader_dll_is_caught(places, built):
    (built.parent / "WebView2Loader.dll").unlink()
    with pytest.raises(InstallError, match="WebView2Loader.dll"):
        install(places, built=built)


def test_install_records_the_project_folder_and_uninstall_removes_it(places, built, tmp_path):
    import json
    install(places, built=built, project=tmp_path / "moved here")
    info = places.app_dir / "install.json"
    assert json.loads(info.read_text(encoding="utf-8")) == {"project": str(tmp_path / "moved here")}
    uninstall(places)
    assert not info.exists()
