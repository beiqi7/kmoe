"""Tests for kmoe.auth module."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

import httpx
import pytest
import respx

from kmoe.auth import _build_user_status, load_session, save_session
from kmoe.client import KmoeClient
from kmoe.models import AppConfig

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture()
def _session_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect session storage to a temporary directory."""
    session_path = tmp_path / "session.enc"
    monkeypatch.setattr("kmoe.auth._get_session_path", lambda: session_path)


@pytest.mark.usefixtures("_session_dir")
def test_save_and_load_roundtrip() -> None:
    """Cookies survive a save -> load roundtrip."""
    cookies = {"session_id": "abc123", "token": "xyz789"}
    save_session(cookies)
    assert load_session() == cookies


@pytest.mark.usefixtures("_session_dir")
def test_load_missing_file() -> None:
    """Returns None when session file does not exist."""
    assert load_session() is None


@pytest.mark.usefixtures("_session_dir")
def test_load_corrupted_file(tmp_path: Path) -> None:
    """Returns None when session file contains garbage."""
    (tmp_path / "session.enc").write_bytes(b"not-valid-fernet-data")
    assert load_session() is None


@pytest.mark.usefixtures("_session_dir")
def test_load_wrong_machine_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Returns None when machine identity changes after save."""
    save_session({"session_id": "abc123"})

    # Simulate a different machine by swapping the key
    wrong_key = base64.urlsafe_b64encode(b"\x00" * 32)
    monkeypatch.setattr("kmoe.auth._get_machine_key", lambda: wrong_key)

    assert load_session() is None


@respx.mock
async def test_build_user_status_falls_back_to_my_page_for_vip_and_level() -> None:
    """When home HTML omits Lv/VIP badges, _build_user_status extracts them from my.php."""
    my_html = (
        "<td>Lv3</td>"
        "VIP開通日期 2026-01-01，VIP期限至 <b>2027-01-01</b>。"
        "Lv3 每月額度 : &nbsp; 3072.0 M , 剩餘 : &nbsp; 0.0 M ,"
        "VIP 每月額度 : 40960.0 M , 剩餘 : 40000.0 M ,"
        "額外額度剩餘 : &nbsp;0.0 M"
    )
    respx.get("https://kxo.moe/my.php").mock(return_value=httpx.Response(200, text=my_html))
    config = AppConfig(preferred_mirror="kxo.moe", rate_limit_delay=0)
    async with KmoeClient(config) as client:
        status = await _build_user_status(client, '<a href="/u/999999/">Profile</a>')

    assert status.uin == "999999"
    assert status.level == 3
    assert status.is_vip is True
    assert status.quota_free_month == pytest.approx(44032.0)
    assert status.quota_remaining == pytest.approx(40000.0)
