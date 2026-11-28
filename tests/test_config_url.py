# -*- coding: utf-8 -*-
"""배포 주소 검증 회귀 테스트.

요청 사양: 배포 주소 기본값은 빈칸, 비어 있으면 배포 서버를 바라본다.
실수로 스페이스 같은 값을 넣어 유통 검증을 통과하지 못해도 배포 서버로
폴백돼야 한다(예외·Crash 없이)."""
import json
import os
import time

from immediatelylaw import config as cfgmod
from immediatelylaw.config import Config, clean_base_url
from immediatelylaw.workers import (BUILTIN_HOSTS, GITHUB_BASE, GITLAB_BASE,
                                    MIRROR_BASE, data_host_list, ensure_ca_bundle,
                                    pick_release)

LEGACY = "https://raw.githubusercontent.com/nazgregory/immediatelylaw-data/dist"


# ---------- clean_base_url ----------
def test_empty_and_blank_fall_back_to_mirror():
    for bad in ("", " ", "   \t \n\u3000", None):
        assert clean_base_url(bad) == ""


def test_non_https_and_hostless_rejected():
    for bad in ("http://example.com", "ftp://example.com", "https://",
                "https:///path", "just text", "https:// ", "203.0.113.7"):
        assert clean_base_url(bad) == ""


def test_legacy_github_data_url_never_survives():
    # 끝의 '/'·내부 공백이 섞인 변형까지 모두 폐기.
    assert clean_base_url(LEGACY) == ""
    assert clean_base_url(LEGACY + "/") == ""
    assert clean_base_url(" " + LEGACY.replace("//", "// ") + " ") == ""


def test_valid_urls_normalized():
    assert clean_base_url("https://203.0.113.7/") == "https://203.0.113.7"
    assert clean_base_url("  https://a.example:8443/dist//  ") == \
        "https://a.example:8443/dist"
    # 내부 공백은 제거 후 재평가(붙여쓰면 유효한 주소가 되는 오타 구제).
    assert clean_base_url("https://a.example /dist") == "https://a.example/dist"


# ---------- Config.load() 자가 치유 ----------
def test_load_normalizes_stale_config(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "data_base_url": LEGACY,                      # 구버전 잔재(현실 사례)
        "mirror_url": "   ",                          # 스페이스 오입력
    }), encoding="utf-8")
    monkeypatch.setattr(cfgmod, "CONFIG_PATH", str(p))
    c = Config()
    assert c["data_base_url"] == ""
    assert c["mirror_url"] == ""


def test_load_keeps_valid_url(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"data_base_url": "https://a.example/dist/"}),
                 encoding="utf-8")
    monkeypatch.setattr(cfgmod, "CONFIG_PATH", str(p))
    assert Config()["data_base_url"] == "https://a.example/dist"


# ---------- workers.data_host_list ----------
def test_builtin_order_is_homepage_github_gitlab():
    assert data_host_list({}) == [MIRROR_BASE, GITHUB_BASE, GITLAB_BASE]
    assert BUILTIN_HOSTS == (MIRROR_BASE, GITHUB_BASE, GITLAB_BASE)
    assert "immediatelylaw.kro.kr" in MIRROR_BASE
    assert "raw.githubusercontent.com" in GITHUB_BASE
    assert "gitlab.aigov.go.kr" in GITLAB_BASE


def test_garbage_channels_never_become_channels():
    cfg = {"data_base_url": " ", "mirror_url": "http://10.0.0.1"}
    assert data_host_list(cfg) == list(BUILTIN_HOSTS)


def test_valid_custom_channel_first_then_builtins():
    cfg = {"data_base_url": "https://a.example/dist/",
           "mirror_url": LEGACY}   # 옛 값 → 제거
    assert data_host_list(cfg) == ["https://a.example/dist", *BUILTIN_HOSTS]


def test_duplicate_channels_collapsed():
    cfg = {"data_base_url": MIRROR_BASE + "/",
           "mirror_url": "https://b.example"}
    assert data_host_list(cfg) == [MIRROR_BASE, GITHUB_BASE, GITLAB_BASE,
                                   "https://b.example"]


def test_api_ip_denial_is_not_offline(tmp_path):
    from immediatelylaw.db import Database
    from immediatelylaw.lawapi import LawApiDenied
    from immediatelylaw import resolver

    class DeniedApi:
        def resolve_current(self, name):
            raise LawApiDenied("IP 미등록")

    d = Database(str(tmp_path / "v.db"))
    try:
        # fresh stamp: verify() only calls data 'current' within 7 days,
        # a hard-coded date turns this test into a time bomb.
        d.set_meta("data_ver", time.strftime("%Y%m%d") + "1800")
        res = {"found": True, "source": "local", "law_name": "민법",
               "art_no": "1", "body": "x", "mst": 1,
               "enforced": "20260101", "pending": 0}
        kind, msg = resolver.verify(d, DeniedApi(), res)
        assert kind == "current"
        assert "오프라인" not in msg
        assert "IP" in msg
    finally:
        d.close()


def test_network_error_stays_offline(tmp_path):
    from immediatelylaw.db import Database
    from immediatelylaw import resolver

    class DownApi:
        def resolve_current(self, name):
            raise OSError("timed out")

    d = Database(str(tmp_path / "v.db"))
    try:
        # fresh stamp: verify() only calls data 'current' within 7 days,
        # a hard-coded date turns this test into a time bomb.
        d.set_meta("data_ver", time.strftime("%Y%m%d") + "1800")
        res = {"found": True, "source": "local", "law_name": "민법",
               "art_no": "1", "body": "x", "mst": 1,
               "enforced": "20260101", "pending": 0}
        kind, msg = resolver.verify(d, DownApi(), res)
        assert kind == "offline"
    finally:
        d.close()


def test_ensure_ca_bundle_points_at_a_real_file():
    path = ensure_ca_bundle()
    assert path and os.path.isfile(path)
    assert os.environ["REQUESTS_CA_BUNDLE"] == path


def test_pick_release_requires_sha_and_keeps_requested_kind():
    doc = {"version": "v2.1.0", "files": {
        "online": {"file": "a.zip", "size": 3, "sha256": "abc"},
        "offline": {"file": "b.zip", "size": "9", "sha256": "def"}}}
    assert pick_release(doc)["file"] == "a.zip"
    assert pick_release(doc, offline=True) == {
        "version": "v2.1.0", "file": "b.zip", "size": 9, "sha256": "def"}
    assert pick_release({"version": "2.1.0", "files": {
        "online": {"file": "a.zip"}}}) is None
