"""Smoke tests for the local FastAPI surface; no real video or API key needed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import shotsheet.web.app as web_app
from shotsheet.render.shotlist_html import render_shot_table
from shotsheet.schema import Camera, Movement, Platform, Shot, ShotSheet, ShotSize, Source
from shotsheet.web.app import SHEET_STORE, app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _scratch_sheet_store() -> None:
    """Keep each test on the scratch file instead of a path another test opened."""
    SHEET_STORE.reset()
    yield
    SHEET_STORE.reset()


def _sheet(file_name: str = "demo.mp4") -> ShotSheet:
    return ShotSheet(
        source=Source(file=file_name, duration_ms=5000, fps=30.0, platform=Platform.DOUYIN),
        shots=[
            Shot(index=0, tc_in="00:00:00:00", tc_out="00:00:02:00", duration_ms=2000),
            Shot(index=1, tc_in="00:00:02:00", tc_out="00:00:05:00", duration_ms=3000),
        ],
    )


def _write_sheet(path: Path, file_name: str) -> None:
    path.write_text(_sheet(file_name).model_dump_json(indent=2), encoding="utf-8")


def _fake_analyze(sheet: ShotSheet):
    def fake(video, *, platform, transcribe=False, **kwargs):
        return sheet

    return fake


def _make_clip(ffmpeg: str, path: Path, segments: list[tuple[str, float]]) -> Path:
    sources: list[str] = []
    for colour, duration in segments:
        sources += ["-f", "lavfi", "-i", f"color=c={colour}:s=160x120:r=30:d={duration}"]
    labels = "".join(f"[{index}:v]" for index in range(len(segments)))
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            *sources,
            "-filter_complex",
            f"{labels}concat=n={len(segments)}:v=1:a=0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture(scope="module")
def ffmpeg_bin() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is not installed")
    return ffmpeg


def test_index_is_the_chinese_single_page() -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert "拉片单" in response.text
    assert "dragenter" in response.text
    assert "cdn" not in response.text.lower()
    assert 'id="apiKey"' in response.text
    assert 'id="provider"' in response.text
    assert 'id="sheetPath"' in response.text
    assert 'id="openSheet"' in response.text
    assert "contenteditable" in response.text


def test_index_exposes_the_caption_box_control() -> None:
    response = client.get("/")

    assert 'id="cbTop" type="number"' in response.text
    assert 'id="cbBottom" type="number"' in response.text
    assert 'id="cbLeft" type="number"' in response.text
    assert 'id="cbRight" type="number"' in response.text
    assert 'value="72"' in response.text
    assert 'value="80"' in response.text
    assert 'value="6"' in response.text
    assert 'value="88"' in response.text


def test_analyze_rejects_a_bad_caption_box_before_the_video(tmp_path) -> None:
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")

    response = client.post(
        "/analyze",
        data={"vision": "false", "path": str(video), "caption_box": "72,60,6,88"},
    )

    assert response.status_code == 400
    assert "top < bottom" in response.json()["detail"]


def test_editable_table_exposes_inline_cells() -> None:
    html = render_shot_table(_sheet(), editable=True)

    assert 'contenteditable="true"' in html
    assert 'data-field="shot_size"' in html
    assert 'data-field="camera"' in html
    assert 'data-field="movement"' in html
    assert 'data-field="props"' in html
    assert 'data-field="scene"' in html
    assert "<select" in html


def test_config_lists_both_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.get("/config")

    assert response.status_code == 200
    payload = response.json()
    assert payload["default_provider"] == "doubao"
    providers = {item["id"]: item for item in payload["providers"]}
    assert set(providers) == {"doubao", "qwen"}
    assert providers["doubao"]["api_key_env"] == "ARK_API_KEY"
    assert providers["qwen"]["model"] == "qwen3-vl-plus"
    assert all(item["available"] is False for item in providers.values())


def test_analyze_needs_a_file_or_path() -> None:
    response = client.post("/analyze", data={"vision": "false"})

    assert response.status_code == 400
    assert "上传" in response.json()["detail"]


def test_analyze_vision_without_key_is_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")

    response = client.post("/analyze", data={"vision": "true", "path": str(video)})

    assert response.status_code == 400
    assert "ARK_API_KEY" in response.json()["detail"]


def test_put_sheet_writes_an_edited_vision_field_to_disk() -> None:
    sheet = _sheet()
    SHEET_STORE.save(sheet, str(SHEET_STORE.path))
    payload = sheet.model_dump(mode="json")
    payload["shots"][0]["shot_size"] = "特写"
    payload["sheet_path"] = str(SHEET_STORE.path)

    response = client.put("/sheet", json=payload)

    assert response.status_code == 200, response.text
    assert response.json()["sheet"]["shots"][0]["shot_size"] == "特写"
    on_disk = json.loads(SHEET_STORE.path.read_text(encoding="utf-8"))
    assert on_disk["shots"][0]["shot_size"] == "特写"
    assert 'data-field="shot_size"' in response.json()["table_html"]


def test_put_sheet_rejects_an_invalid_enum_without_overwriting() -> None:
    sheet = _sheet()
    SHEET_STORE.save(sheet, str(SHEET_STORE.path))
    payload = sheet.model_dump(mode="json")
    payload["shots"][0]["shot_size"] = "半身"
    payload["sheet_path"] = str(SHEET_STORE.path)

    response = client.put("/sheet", json=payload)

    assert response.status_code == 422
    on_disk = json.loads(SHEET_STORE.path.read_text(encoding="utf-8"))
    assert on_disk["shots"][0]["shot_size"] is None


def test_put_sheet_requires_a_target_path() -> None:
    sheet = _sheet()
    SHEET_STORE.save(sheet, str(SHEET_STORE.path))
    payload = sheet.model_dump(mode="json")

    response = client.put("/sheet", json=payload)

    assert response.status_code == 409
    assert "sheet_path" in response.json()["detail"]


def test_open_sheet_points_edits_at_the_users_file(tmp_path) -> None:
    path = tmp_path / "shots.json"
    path.write_text(_sheet().model_dump_json(indent=2), encoding="utf-8")

    opened = client.post("/sheet/open", json={"path": str(path)})

    assert opened.status_code == 200, opened.text
    assert opened.json()["sheet_path"] == str(path.resolve())
    payload = opened.json()["sheet"]
    payload["shots"][0]["shot_size"] = "近景"
    payload["sheet_path"] = opened.json()["sheet_path"]

    saved = client.put("/sheet", json=payload)

    assert saved.status_code == 200, saved.text
    assert saved.json()["sheet_path"] == str(path.resolve())
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["shots"][0]["shot_size"] == "近景"


def test_put_sheet_rejects_a_stale_sheet_path(tmp_path) -> None:
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    _write_sheet(a, "a.mp4")
    _write_sheet(b, "b.mp4")
    a_before = a.read_bytes()
    b_before = b.read_bytes()

    opened_a = client.post("/sheet/open", json={"path": str(a)})
    assert opened_a.status_code == 200
    stale_path = opened_a.json()["sheet_path"]
    payload = opened_a.json()["sheet"]
    payload["shots"][0]["shot_size"] = "中景"
    payload["sheet_path"] = stale_path

    opened_b = client.post("/sheet/open", json={"path": str(b)})
    assert opened_b.status_code == 200
    assert opened_b.json()["sheet_path"] == str(b.resolve())

    saved = client.put("/sheet", json=payload)

    assert saved.status_code == 409
    assert "sheet_path" in saved.json()["detail"]
    assert a.read_bytes() == a_before
    assert b.read_bytes() == b_before


def test_put_sheet_writes_to_the_currently_open_file(tmp_path) -> None:
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    _write_sheet(a, "a.mp4")
    _write_sheet(b, "b.mp4")
    b_before = b.read_bytes()

    opened = client.post("/sheet/open", json={"path": str(a)})
    payload = opened.json()["sheet"]
    payload["shots"][0]["shot_size"] = "中景"
    payload["sheet_path"] = opened.json()["sheet_path"]

    saved = client.put("/sheet", json=payload)

    assert saved.status_code == 200, saved.text
    assert saved.json()["sheet_path"] == str(a.resolve())
    assert json.loads(a.read_text(encoding="utf-8"))["shots"][0]["shot_size"] == "中景"
    assert b.read_bytes() == b_before


def test_analysis_does_not_overwrite_a_sheet_opened_during_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    user = tmp_path / "user.json"
    _write_sheet(user, "user.mp4")
    user_before = user.read_bytes()
    analysis_sheet = _sheet("analysis.mp4")

    def analyze_and_open(video, *, platform, transcribe=False, **kwargs):
        # Simulate another tab opening user.json while the analysis is running.
        SHEET_STORE.open(user.resolve())
        return analysis_sheet

    monkeypatch.setattr(web_app, "analyze_video", analyze_and_open)
    video = tmp_path / "analysis.mp4"
    video.write_bytes(b"not a real video")

    response = client.post("/analyze", data={"vision": "false", "path": str(video)})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert user.read_bytes() == user_before
    assert payload["sheet"]["source"]["file"] == "analysis.mp4"
    assert payload["sheet_path"] != str(user.resolve())
    assert Path(payload["sheet_path"]).is_file()


def test_page_sends_the_last_sheet_path_and_rechecks_vision_on_paste() -> None:
    page = client.get("/").text

    assert 'if (available.length) $("vision").checked = true;' in page
    assert '$("vision").checked = available.length > 0' not in page
    assert 'if (hasKey) $("vision").checked = true;' in page
    assert "JSON.stringify({ ...next, sheet_path: state.sheetPath })" in page


def test_open_sheet_reports_a_missing_file(tmp_path) -> None:
    response = client.post("/sheet/open", json={"path": str(tmp_path / "missing.json")})

    assert response.status_code == 404
    assert "找不到" in response.json()["detail"]


def test_open_sheet_rejects_json_that_is_not_a_sheet(tmp_path) -> None:
    path = tmp_path / "other.json"
    path.write_text('{"hello": "world"}', encoding="utf-8")

    response = client.post("/sheet/open", json={"path": str(path)})

    assert response.status_code == 400
    assert "分镜表" in response.json()["detail"]


def test_open_sheet_needs_a_path() -> None:
    response = client.post("/sheet/open", json={"path": "  "})

    assert response.status_code == 400
    assert "路径" in response.json()["detail"]


def _described(sheet: ShotSheet) -> ShotSheet:
    shots = [
        shot.model_copy(
            update={
                "shot_size": ShotSize.CLOSE_UP,
                "camera": Camera.STATIC,
                "movement": Movement.NONE,
                "props": ["杯子"],
                "scene": "桌面",
            }
        )
        for shot in sheet.shots
    ]
    return sheet.model_copy(update={"shots": shots})


def test_analyze_vision_off_with_pasted_key_reports_the_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    calls: list[dict[str, object]] = []

    def fake_describe(sheet, video, **kwargs):
        calls.append(kwargs)
        return _described(sheet)

    monkeypatch.setattr(web_app, "describe_sheet", fake_describe)
    monkeypatch.setattr(web_app, "analyze_video", _fake_analyze(_sheet()))
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")

    response = client.post(
        "/analyze",
        data={"vision": "false", "path": str(video), "api_key": "sk-pasted-test-key"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert calls == []
    assert any("没有视觉描述" in warning for warning in payload["warnings"])
    for field in ("shot_size", "camera", "movement", "scene"):
        assert payload["sheet"]["shots"][0][field] is None
    assert payload["sheet"]["shots"][0]["props"] == []
    assert "sk-pasted-test-key" not in response.text


def test_analyze_vision_on_with_pasted_key_calls_describe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    calls: list[dict[str, object]] = []

    def fake_describe(sheet, video, **kwargs):
        calls.append(kwargs)
        return _described(sheet)

    monkeypatch.setattr(web_app, "describe_sheet", fake_describe)
    monkeypatch.setattr(web_app, "analyze_video", _fake_analyze(_sheet()))
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")

    response = client.post(
        "/analyze",
        data={"vision": "true", "path": str(video), "api_key": "sk-pasted-test-key"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(calls) == 1
    assert calls[0]["provider"] == "doubao"
    assert calls[0]["api_key"] == "sk-pasted-test-key"
    shot = payload["sheet"]["shots"][0]
    assert shot["shot_size"] == "特写"
    assert shot["camera"] == "固定"
    assert shot["movement"] == "无"
    assert shot["props"] == ["杯子"]
    assert shot["scene"] == "桌面"
    assert not any("没有视觉描述" in warning for warning in payload["warnings"])


def test_analyze_vision_off_without_key_keeps_the_ark_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(web_app, "analyze_video", _fake_analyze(_sheet()))
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")

    response = client.post("/analyze", data={"vision": "false", "path": str(video)})

    assert response.status_code == 200, response.text
    warnings = response.json()["warnings"]
    assert any("ARK_API_KEY" in warning and "没有视觉描述" in warning for warning in warnings)


@pytest.fixture(scope="module")
def solid_clip(ffmpeg_bin: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_clip(
        ffmpeg_bin, tmp_path_factory.mktemp("web-solid") / "solid.mp4", [("black", 4)]
    )


@pytest.fixture(scope="module")
def two_shot_clip(ffmpeg_bin: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_clip(
        ffmpeg_bin,
        tmp_path_factory.mktemp("web-two") / "two.mp4",
        [("red", 2), ("blue", 2)],
    )


@pytest.fixture(scope="module")
def three_shot_clip(ffmpeg_bin: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_clip(
        ffmpeg_bin,
        tmp_path_factory.mktemp("web-three") / "three.mp4",
        [("red", 2), ("blue", 2), ("green", 2)],
    )


def test_analyze_reports_the_single_shot_warning(
    monkeypatch: pytest.MonkeyPatch, solid_clip: Path
) -> None:
    monkeypatch.setenv("ARK_API_KEY", "dummy")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.post("/analyze", data={"vision": "false", "path": str(solid_clip)})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["sheet"]["shots"]) == 1
    assert payload["sheet"]["source"]["duration_ms"] == 4000
    assert any("found 1 shot" in warning for warning in payload["warnings"])


def test_analyze_stream_reports_the_single_shot_warning(
    monkeypatch: pytest.MonkeyPatch, solid_clip: Path
) -> None:
    monkeypatch.setenv("ARK_API_KEY", "dummy")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.post(
        "/analyze", data={"vision": "false", "path": str(solid_clip), "stream": "true"}
    )

    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    done = next(event for event in events if event.get("type") == "done")
    assert len(done["sheet"]["shots"]) == 1
    assert any("found 1 shot" in warning for warning in done["warnings"])


def test_analyze_two_shot_clip_has_no_single_shot_warning(
    monkeypatch: pytest.MonkeyPatch, two_shot_clip: Path
) -> None:
    monkeypatch.setenv("ARK_API_KEY", "dummy")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.post("/analyze", data={"vision": "false", "path": str(two_shot_clip)})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["sheet"]["shots"]) == 2
    assert not any("found 1 shot" in warning for warning in payload["warnings"])


def test_analyze_three_shot_clip_has_no_single_shot_warning(
    monkeypatch: pytest.MonkeyPatch, three_shot_clip: Path
) -> None:
    monkeypatch.setenv("ARK_API_KEY", "dummy")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.post("/analyze", data={"vision": "false", "path": str(three_shot_clip)})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["sheet"]["shots"]) == 3
    assert not any("found 1 shot" in warning for warning in payload["warnings"])


def test_analyze_single_shot_without_ark_key_keeps_both_warnings(
    monkeypatch: pytest.MonkeyPatch, solid_clip: Path
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    response = client.post("/analyze", data={"vision": "false", "path": str(solid_clip)})

    assert response.status_code == 200, response.text
    warnings = response.json()["warnings"]
    assert any("ARK_API_KEY" in warning for warning in warnings)
    assert any("found 1 shot" in warning for warning in warnings)
