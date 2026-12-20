"""Tests for the vision-description wiring that do not touch the network."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shotsheet.cli import app
from shotsheet.pipeline.analyze import AnalyzeError, analyze_video
from shotsheet.pipeline.describe import (
    DEFAULT_PROVIDER,
    PROVIDERS,
    _extract_frames,
    describe_sheet,
    get_provider,
    has_api_key,
    require_api_key,
    vision_coverage,
)
from shotsheet.schema import Camera, Movement, Platform, Shot, ShotSheet, ShotSize, Source


def _sheet() -> ShotSheet:
    return ShotSheet(
        source=Source(file="demo.mp4", duration_ms=5000, fps=30.0, platform=Platform.DOUYIN),
        shots=[
            Shot(index=0, tc_in="00:00:00:00", tc_out="00:00:02:00", duration_ms=2000),
            Shot(index=1, tc_in="00:00:02:00", tc_out="00:00:05:00", duration_ms=3000),
        ],
    )


def test_default_provider_is_the_planned_doubao_model() -> None:
    provider = get_provider()

    assert provider.name == DEFAULT_PROVIDER == "doubao"
    assert provider.model == "doubao-seed-2-1-pro-260915"
    assert provider.api_key_env == "ARK_API_KEY"
    assert provider.base_url.startswith("https://ark.cn-beijing.volces.com/api/v3")
    assert PROVIDERS["qwen"].model == "qwen3-vl-plus"


def test_missing_key_fails_before_touching_the_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    with pytest.raises(AnalyzeError) as excinfo:
        describe_sheet(_sheet(), Path("does-not-exist.mp4"))

    message = str(excinfo.value)
    assert "ARK_API_KEY" in message
    assert "DASHSCOPE_API_KEY" in message
    assert "--no-vision" in message


def test_missing_qwen_key_names_dashscope_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    with pytest.raises(AnalyzeError, match="DASHSCOPE_API_KEY"):
        describe_sheet(_sheet(), Path("does-not-exist.mp4"), provider="qwen")


def test_unknown_provider_lists_the_choices() -> None:
    with pytest.raises(AnalyzeError, match="doubao, qwen"):
        get_provider("openai")


def test_key_helpers_read_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARK_API_KEY", "test-key")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    provider, key = require_api_key()
    assert provider.name == "doubao"
    assert key == "test-key"
    assert has_api_key("doubao") is True
    assert has_api_key("qwen") is False


def test_cli_describe_no_vision_leaves_fields_empty(tmp_path: Path) -> None:
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"not a real video")
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(), encoding="utf-8")
    output = tmp_path / "described.json"

    result = CliRunner().invoke(
        app,
        [
            "describe",
            str(video),
            "--sheet",
            str(sheet_path),
            "--no-vision",
            "-o",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["rules"] == "cn-platforms.yaml#douyin"
    for shot in payload["shots"]:
        assert shot["shot_size"] is None
        assert shot["camera"] is None
        assert shot["movement"] is None
        assert shot["props"] == []
        assert shot["scene"] is None
    assert output.with_suffix(".html").is_file()


def _install_fake_vision(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reply: str) -> Path:
    """Point describe_sheet at a fake HTTP client and a fake frame extractor."""
    import httpx

    from shotsheet.pipeline import describe as describe_module

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self) -> dict:
            return {"choices": [{"message": {"content": reply}}]}

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def post(self, *args: object, **kwargs: object) -> FakeResponse:
            return FakeResponse()

    video = tmp_path / "demo.mp4"
    video.write_bytes(b"fake video")
    monkeypatch.setattr(describe_module.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(describe_module, "_extract_frames", lambda *args, **kwargs: [b"frame"])
    monkeypatch.setattr(httpx, "Client", FakeClient)
    return video


def test_valid_vision_payload_merges_all_five_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reply = (
        '{"shot_size":"特写","camera":"平视","movement":"推",'
        '"props":["马克杯","手机"],"scene":"厨房台面"}'
    )
    video = _install_fake_vision(monkeypatch, tmp_path, reply)

    sheet = describe_sheet(_sheet(), video, api_key="test-key", concurrency=1)

    for shot in sheet.shots:
        assert shot.shot_size is ShotSize.CLOSE_UP
        assert shot.camera is Camera.EYE_LEVEL
        assert shot.movement is Movement.PUSH_IN
        assert shot.props == ["马克杯", "手机"]
        assert shot.scene == "厨房台面"
    assert vision_coverage(sheet) == (2, 2)


def test_invalid_enum_values_are_logged_and_left_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    reply = '{"shot_size":"半身","camera":"平视","movement":"推","props":[],"scene":"厨房台面"}'
    video = _install_fake_vision(monkeypatch, tmp_path, reply)

    with caplog.at_level(logging.WARNING, logger="shotsheet.pipeline.describe"):
        sheet = describe_sheet(_sheet(), video, api_key="test-key", concurrency=1)

    assert "半身" in caplog.text
    assert "shot_size" in caplog.text
    assert all(shot.shot_size is None for shot in sheet.shots)
    assert vision_coverage(sheet) == (0, 2)


def test_cli_describe_accepts_a_sheet_as_the_positional_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(), encoding="utf-8")

    result = CliRunner().invoke(
        app, ["describe", str(sheet_path), "-o", str(tmp_path / "out.json")]
    )

    assert result.exit_code == 1
    message = result.output + result.stderr
    assert "ARK_API_KEY" in message
    assert "DASHSCOPE_API_KEY" in message
    assert "--no-vision" in message
    assert "could not open" not in message
    assert "as a video" not in message


def test_cli_describe_sheet_positional_with_no_vision(tmp_path: Path) -> None:
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(), encoding="utf-8")
    output = tmp_path / "described.json"

    result = CliRunner().invoke(
        app, ["describe", str(sheet_path), "--no-vision", "-o", str(output)]
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["rules"] == "cn-platforms.yaml#douyin"
    assert len(payload["shots"]) == 2


def test_cli_reports_vision_coverage_and_warns_below_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "demo.mp4").write_bytes(b"fake video")
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(), encoding="utf-8")
    monkeypatch.setenv("ARK_API_KEY", "test-key")

    def fake_describe(sheet, video, *, provider, api_key, progress=None):
        described = sheet.shots[0].model_copy(
            update={
                "shot_size": ShotSize.CLOSE_UP,
                "camera": Camera.EYE_LEVEL,
                "movement": Movement.NONE,
                "scene": "厨房台面",
            }
        )
        return sheet.model_copy(update={"shots": [described, sheet.shots[1]]})

    monkeypatch.setattr("shotsheet.cli.describe_sheet", fake_describe)

    result = CliRunner().invoke(
        app, ["describe", str(sheet_path), "-o", str(tmp_path / "out.json")]
    )

    assert result.exit_code == 0, result.output
    message = result.output + result.stderr
    assert "vision coverage: 1/2 shots" in message
    assert "warning:" in message


def _make_color_clip(ffmpeg: str, path: Path, segments: list[tuple[str, float]]) -> Path:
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


@pytest.fixture(scope="module")
def shorttail_clip(tmp_path_factory: pytest.TempPathFactory, ffmpeg_bin: str) -> Path:
    """1 s red, 1 s blue and a 0.1 s (3-frame) green final shot at 30 fps."""
    return _make_color_clip(
        ffmpeg_bin,
        tmp_path_factory.mktemp("shorttail") / "shorttail.mp4",
        [("red", 1), ("blue", 1), ("green", 0.1)],
    )


@pytest.fixture(scope="module")
def mid3_clip(tmp_path_factory: pytest.TempPathFactory, ffmpeg_bin: str) -> Path:
    """1 s red, 0.1 s blue, 1 s green: the 3-frame blue shot is in the middle."""
    return _make_color_clip(
        ffmpeg_bin,
        tmp_path_factory.mktemp("mid3") / "mid3.mp4",
        [("red", 1), ("blue", 0.1), ("green", 1)],
    )


@pytest.fixture(scope="module")
def control_clip(tmp_path_factory: pytest.TempPathFactory, ffmpeg_bin: str) -> Path:
    """Three 1-second shots (red, blue, green), all long enough for three samples."""
    return _make_color_clip(
        ffmpeg_bin,
        tmp_path_factory.mktemp("control") / "control.mp4",
        [("red", 1), ("blue", 1), ("green", 1)],
    )


def _probe_colour(ffmpeg: str, jpeg: bytes, tmp_path: Path) -> str:
    frame_path = tmp_path / "probe.jpg"
    frame_path.write_bytes(jpeg)
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(frame_path),
            "-vf",
            "scale=1:1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    red, green, blue = result.stdout[:3]
    if red > green + 50 and red > blue + 50:
        return "red"
    if blue > red + 50 and blue > green + 50:
        return "blue"
    if green > red + 50 and green > blue + 50:
        return "green"
    raise AssertionError(f"unexpected colour {(red, green, blue)}")


def test_short_final_shot_samples_stay_inside_the_shot(
    shorttail_clip: Path, ffmpeg_bin: str, tmp_path: Path
) -> None:
    sheet = analyze_video(shorttail_clip)

    assert len(sheet.shots) == 3
    last = sheet.shots[-1]
    assert (last.tc_in, last.tc_out, last.duration_ms) == (
        "00:00:02:00",
        "00:00:02:03",
        100,
    )
    for shot, colour in zip(sheet.shots, ("red", "blue", "green"), strict=True):
        frames = _extract_frames(ffmpeg_bin, shorttail_clip, shot, sheet.source.fps)
        assert len(frames) == 3
        assert [_probe_colour(ffmpeg_bin, frame, tmp_path) for frame in frames] == [colour] * 3


def test_three_frame_middle_shot_samples_only_its_own_frames(
    mid3_clip: Path, ffmpeg_bin: str, tmp_path: Path
) -> None:
    shots = [
        Shot(index=0, tc_in="00:00:00:00", tc_out="00:00:01:00", duration_ms=1000),
        Shot(index=1, tc_in="00:00:01:00", tc_out="00:00:01:03", duration_ms=100),
        Shot(index=2, tc_in="00:00:01:03", tc_out="00:00:02:03", duration_ms=1000),
    ]

    for shot, colour in zip(shots, ("red", "blue", "green"), strict=True):
        frames = _extract_frames(ffmpeg_bin, mid3_clip, shot, 30.0)
        assert [_probe_colour(ffmpeg_bin, frame, tmp_path) for frame in frames] == [colour] * 3


def test_control_shots_each_sample_their_own_colour(
    control_clip: Path, ffmpeg_bin: str, tmp_path: Path
) -> None:
    sheet = analyze_video(control_clip)

    assert len(sheet.shots) == 3
    for shot, colour in zip(sheet.shots, ("red", "blue", "green"), strict=True):
        frames = _extract_frames(ffmpeg_bin, control_clip, shot, sheet.source.fps)
        assert [_probe_colour(ffmpeg_bin, frame, tmp_path) for frame in frames] == [colour] * 3


def test_describe_sheet_completes_on_a_short_final_shot(
    shorttail_clip: Path, ffmpeg_bin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from shotsheet.pipeline import describe as describe_module

    reply = (
        '{"shot_size":"特写","camera":"固定","movement":"无",'
        '"props":["色块"],"scene":"纯色测试画面"}'
    )

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self) -> dict:
            return {"choices": [{"message": {"content": reply}}]}

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def post(self, *args: object, **kwargs: object) -> FakeResponse:
            return FakeResponse()

    sheet = analyze_video(shorttail_clip)
    monkeypatch.setattr(describe_module.shutil, "which", lambda name: ffmpeg_bin)
    monkeypatch.setattr(httpx, "Client", FakeClient)

    described = describe_sheet(sheet, shorttail_clip, api_key="dummy", concurrency=1)

    assert len(described.shots) == 3
    assert all(shot.shot_size is ShotSize.CLOSE_UP for shot in described.shots)
    assert all(shot.camera is Camera.STATIC for shot in described.shots)
    assert all(shot.movement is Movement.NONE for shot in described.shots)
    assert all(shot.scene == "纯色测试画面" for shot in described.shots)
