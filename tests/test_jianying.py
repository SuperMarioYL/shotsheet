"""Tests for the Jianying draft exporter; no 剪映 install or media is needed."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shotsheet.cli import app
from shotsheet.render.jianying import (
    DRAFT_NEW_VERSION,
    DRAFT_VERSION,
    describe_draft_plan,
    export_jianying_draft,
    plan_jianying_draft,
)
from shotsheet.schema import Caption, Platform, Shot, ShotSheet, Source


def _sheet(
    *,
    platform: Platform = Platform.DOUYIN,
    captions: bool = True,
    fps: float = 30.0,
) -> ShotSheet:
    shots = [
        Shot(
            index=0,
            tc_in="00:00:00:00",
            tc_out="00:00:02:00",
            duration_ms=2000,
            caption=Caption(text="开场就在厨房", in_ms=200, out_ms=1800) if captions else None,
        ),
        Shot(
            index=1,
            tc_in="00:00:02:00",
            tc_out="00:00:05:00",
            duration_ms=3000,
            caption=Caption(text="她把杯子推过来", in_ms=2100, out_ms=4900) if captions else None,
        ),
        Shot(
            index=2,
            tc_in="00:00:05:00",
            tc_out="00:00:10:00",
            duration_ms=5000,
        ),
    ]
    return ShotSheet(
        source=Source(file="demo.mp4", duration_ms=10_000, fps=fps, platform=platform),
        shots=shots,
    )


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_export_writes_schema_tracks_and_microsecond_timing(tmp_path: Path) -> None:
    result = export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    content = _load(result.content_path)
    assert content["version"] == DRAFT_VERSION == 360000
    assert content["new_version"] == DRAFT_NEW_VERSION == "75.0.0"
    assert content["duration"] == 10_000_000
    assert content["canvas_config"] == {"height": 1920, "ratio": "original", "width": 1080}
    assert content["id"]
    for key in ("canvas_config", "tracks", "materials", "config", "color_space"):
        assert key in content

    assert result.video_segments == 3
    assert result.text_segments == 2
    video_track = next(track for track in content["tracks"] if track["type"] == "video")
    text_track = next(track for track in content["tracks"] if track["type"] == "text")
    assert [segment["target_timerange"] for segment in video_track["segments"]] == [
        {"duration": 2_000_000, "start": 0},
        {"duration": 3_000_000, "start": 2_000_000},
        {"duration": 5_000_000, "start": 5_000_000},
    ]
    assert [segment["source_timerange"] for segment in video_track["segments"]] == [
        {"duration": 2_000_000, "start": 0},
        {"duration": 3_000_000, "start": 2_000_000},
        {"duration": 5_000_000, "start": 5_000_000},
    ]
    assert len(content["materials"]["videos"]) == 1
    assert len(content["materials"]["texts"]) == 2
    assert len(text_track["segments"]) == 2
    assert text_track["segments"][0]["target_timerange"] == {
        "duration": 1_600_000,
        "start": 200_000,
    }
    assert text_track["segments"][1]["target_timerange"] == {
        "duration": 2_800_000,
        "start": 2_100_000,
    }


def test_export_writes_meta_and_root_meta_for_registration(tmp_path: Path) -> None:
    result = export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    content = _load(result.content_path)
    meta = _load(result.meta_path)
    root_meta = _load(result.root_meta_path)

    assert result.project_dir == tmp_path / "demo"
    assert meta["draft_id"] == content["id"]
    assert meta["draft_name"] == "demo"
    assert meta["draft_json_file"] == "draft_content.json"
    assert meta["draft_fold_path"] == str(result.project_dir.resolve())
    assert meta["tm_duration"] == 10_000_000
    assert meta["draft_materials"][0]["type"] == 0
    assert meta["draft_materials"][0]["value"][0]["metetype"] == "video"

    assert root_meta["draft_ids"] == [content["id"]]
    assert root_meta["root_path"] == str(tmp_path.resolve())
    entry = root_meta["all_draft_store"][0]
    assert entry["draft_id"] == content["id"]
    assert entry["draft_fold_path"] == str(result.project_dir.resolve())
    assert entry["draft_root_path"] == str(tmp_path.resolve())


def test_canvas_follows_the_platform_aspect_ratio(tmp_path: Path) -> None:
    result = export_jianying_draft(
        _sheet(platform=Platform.XIAOHONGSHU), tmp_path, draft_name="xhs"
    )

    assert _load(result.content_path)["canvas_config"] == {
        "height": 1440,
        "ratio": "original",
        "width": 1080,
    }


def test_default_draft_name_includes_platform_and_aspect(tmp_path: Path) -> None:
    douyin = export_jianying_draft(_sheet(platform=Platform.DOUYIN), tmp_path / "douyin")
    xhs = export_jianying_draft(_sheet(platform=Platform.XIAOHONGSHU), tmp_path / "xhs")

    assert douyin.project_dir.name == "demo-douyin-9x16"
    assert xhs.project_dir.name == "demo-xiaohongshu-3x4"


def test_same_draft_name_and_file_still_differ_by_platform(tmp_path: Path) -> None:
    douyin = export_jianying_draft(
        _sheet(platform=Platform.DOUYIN), tmp_path / "d", draft_name="same"
    )
    xhs = export_jianying_draft(
        _sheet(platform=Platform.XIAOHONGSHU), tmp_path / "x", draft_name="same"
    )

    assert _load(douyin.content_path)["id"] != _load(xhs.content_path)["id"]


def test_the_overwrite_guard_separates_platforms_in_one_draft_root(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(platform=Platform.DOUYIN), tmp_path, draft_name="shared")
    before = _load(tmp_path / "shared" / "draft_content.json")

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(_sheet(platform=Platform.XIAOHONGSHU), tmp_path, draft_name="shared")

    assert _load(tmp_path / "shared" / "draft_content.json") == before


def test_microseconds_follow_the_real_frame_rate(tmp_path: Path) -> None:
    sheet = ShotSheet(
        source=Source(
            file="ntsc.mp4", duration_ms=6006, fps=30000 / 1001, platform=Platform.DOUYIN
        ),
        shots=[Shot(index=0, tc_in="00:00:00:00", tc_out="00:00:06:00", duration_ms=6006)],
    )
    result = export_jianying_draft(sheet, tmp_path, draft_name="ntsc")

    segment = _load(result.content_path)["tracks"][0]["segments"][0]
    # Frame 180 at 29.97 fps is 6.006 s, not 6.000 s.
    assert segment["target_timerange"]["duration"] == 6_006_000


def test_export_is_byte_identical_when_rerun(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    first = {path.name: path.read_bytes() for path in (tmp_path / "demo").glob("*.json")}
    first["root_meta_info.json"] = (tmp_path / "root_meta_info.json").read_bytes()

    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    second = {path.name: path.read_bytes() for path in (tmp_path / "demo").glob("*.json")}
    second["root_meta_info.json"] = (tmp_path / "root_meta_info.json").read_bytes()

    assert first == second


def test_without_captions_there_is_no_text_track(tmp_path: Path) -> None:
    result = export_jianying_draft(_sheet(captions=False), tmp_path, draft_name="silent")

    content = _load(result.content_path)
    assert result.text_segments == 0
    assert [track["type"] for track in content["tracks"]] == ["video"]
    assert content["materials"]["texts"] == []


def test_video_path_is_embedded_as_material_path(tmp_path: Path) -> None:
    clip = tmp_path / "demo.mp4"
    clip.write_bytes(b"not really a video")
    out = tmp_path / "draft"

    result = export_jianying_draft(_sheet(), out, draft_name="demo", video_path=clip)

    video = _load(result.content_path)["materials"]["videos"][0]
    assert video["path"] == str(clip.resolve())
    assert video["media_path"] == str(clip.resolve())
    assert _load(result.meta_path)["draft_materials"][0]["value"][0]["file_Path"] == str(
        clip.resolve()
    )


def test_export_merges_an_existing_root_meta(tmp_path: Path) -> None:
    root_meta = tmp_path / "root_meta_info.json"
    root_meta.write_text(
        json.dumps(
            {
                "all_draft_store": [{"draft_id": "other", "draft_name": "other"}],
                "draft_ids": ["other"],
                "root_path": "/keep/this",
            }
        ),
        encoding="utf-8",
    )

    result = export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    data = _load(root_meta)
    ids = [entry["draft_id"] for entry in data["all_draft_store"]]
    assert ids == ["other", _load(result.content_path)["id"]]
    assert data["draft_ids"] == ids
    assert data["root_path"] == "/keep/this"


def test_export_refuses_to_replace_a_different_draft_folder(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    content_path = tmp_path / "demo" / "draft_content.json"
    original_id = _load(content_path)["id"]
    other = _sheet().model_copy(
        update={"source": _sheet().source.model_copy(update={"file": "other.mp4"})}
    )

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(other, tmp_path, draft_name="demo")

    assert _load(content_path)["id"] == original_id


@pytest.mark.parametrize("name", ["../escape", "nested/name", "..", "  "])
def test_draft_name_must_be_a_single_folder(name: str) -> None:
    with pytest.raises(ValueError):
        plan_jianying_draft(_sheet(), draft_name=name)


def test_describe_plan_prints_tracks_and_does_not_write(tmp_path: Path) -> None:
    plan = plan_jianying_draft(_sheet(), draft_name="demo")

    text = describe_draft_plan(plan, tmp_path)

    assert "root_meta_info.json" in text
    assert "canvas 1080x1920 (9:16), 00:00:10.000 total" in text
    assert "video track: 3 segment(s)" in text
    assert "#01 00:00:00.000 -> 00:00:02.000" in text
    assert "text track: 2 segment(s)" in text
    assert "'开场就在厨房'" in text
    assert list(tmp_path.iterdir()) == []


def test_cli_export_dry_run_writes_nothing(tmp_path: Path) -> None:
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(indent=2), encoding="utf-8")
    out = tmp_path / "draft-root"

    result = CliRunner().invoke(
        app,
        ["export", str(sheet_path), "--jianying-dir", str(out), "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert "video track: 3 segment(s)" in result.output
    assert "text track: 2 segment(s)" in result.output
    assert not out.exists()


def test_cli_export_writes_a_draft_root(tmp_path: Path) -> None:
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(indent=2), encoding="utf-8")
    out = tmp_path / "draft-root"

    result = CliRunner().invoke(
        app,
        [
            "export",
            str(sheet_path),
            "--jianying-dir",
            str(out),
            "--draft-name",
            "cli-demo",
        ],
    )

    assert result.exit_code == 0, result.output
    assert (out / "root_meta_info.json").is_file()
    assert (out / "cli-demo" / "draft_content.json").is_file()
    assert (out / "cli-demo" / "draft_meta_info.json").is_file()
    assert "3 video + 2 text segment(s)" in result.output


def test_cli_export_rejects_a_bad_sheet(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"source": {}}', encoding="utf-8")

    result = CliRunner().invoke(app, ["export", str(bad), "--jianying-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "not a shot sheet" in result.output


@contextmanager
def _file_size_limit(limit: int) -> Iterator[None]:
    try:
        import resource
    except ImportError:
        pytest.skip("RLIMIT_FSIZE is not available on this platform")
    if not hasattr(resource, "RLIMIT_FSIZE"):
        pytest.skip("RLIMIT_FSIZE is not available on this platform")
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_failed_reexport_keeps_existing_content_and_retry_succeeds(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    content_path = tmp_path / "demo" / "draft_content.json"
    original = content_path.read_bytes()

    with _file_size_limit(50):
        with pytest.raises(OSError):
            export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    assert content_path.read_bytes() == original
    assert _load(content_path)["version"] == DRAFT_VERSION
    assert [path for path in tmp_path.rglob("*.tmp")] == []

    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    assert content_path.read_bytes() == original


def test_failed_root_meta_write_keeps_existing_entries_and_allows_later_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shotsheet.render import jianying as jianying_module

    root_meta = tmp_path / "root_meta_info.json"
    root_meta.write_text(
        json.dumps(
            {
                "all_draft_store": [
                    {
                        "draft_id": "other",
                        "draft_name": "other",
                        "draft_fold_path": str((tmp_path / "other").resolve()),
                    }
                ],
                "draft_ids": ["other"],
                "root_path": "/keep/this",
            }
        ),
        encoding="utf-8",
    )
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    before = root_meta.read_bytes()
    first = _load(root_meta)
    assert sorted(entry["draft_name"] for entry in first["all_draft_store"]) == ["demo", "other"]
    assert len(first["draft_ids"]) == 2

    original_write = jianying_module._write_json

    def fail_root_meta(path: Path, payload: dict[str, object]) -> None:
        if path.name == "root_meta_info.json":
            raise OSError(27, "File too large")
        original_write(path, payload)

    monkeypatch.setattr(jianying_module, "_write_json", fail_root_meta)
    with pytest.raises(OSError):
        export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    assert root_meta.read_bytes() == before
    after = _load(root_meta)
    assert sorted(entry["draft_name"] for entry in after["all_draft_store"]) == ["demo", "other"]
    assert len(after["draft_ids"]) == 2
    assert [path for path in tmp_path.rglob("*.tmp")] == []

    monkeypatch.setattr(jianying_module, "_write_json", original_write)
    other = _sheet().model_copy(
        update={"source": _sheet().source.model_copy(update={"file": "later.mp4"})}
    )
    export_jianying_draft(other, tmp_path, draft_name="later")
    later = _load(root_meta)
    assert sorted(entry["draft_name"] for entry in later["all_draft_store"]) == [
        "demo",
        "later",
        "other",
    ]
    assert len(later["draft_ids"]) == 3


def test_truncated_draft_content_allows_retry(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    project.mkdir()
    content_path = project / "draft_content.json"
    content_path.write_text('{"id": "trunc', encoding="utf-8")

    result = export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    assert result.content_path == content_path
    assert _load(content_path)["version"] == DRAFT_VERSION


def test_different_captions_with_same_timing_cannot_overwrite(tmp_path: Path) -> None:
    sheet_a = _sheet()
    sheet_b = sheet_a.model_copy(
        update={
            "shots": [
                shot.model_copy(
                    update={"caption": Caption(text=f"B-shot{index}", in_ms=100, out_ms=900)}
                )
                for index, shot in enumerate(sheet_a.shots)
            ]
        }
    )
    export_jianying_draft(sheet_a, tmp_path, draft_name="demo")
    content_path = tmp_path / "demo" / "draft_content.json"
    before = content_path.read_bytes()

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(sheet_b, tmp_path, draft_name="demo")

    assert content_path.read_bytes() == before


def test_different_material_path_cannot_overwrite(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    content_path = tmp_path / "demo" / "draft_content.json"
    meta_path = tmp_path / "demo" / "draft_meta_info.json"
    content_before = content_path.read_bytes()
    meta_before = meta_path.read_bytes()

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(_sheet(), tmp_path, draft_name="demo", video_path="/other/demo.mp4")

    assert content_path.read_bytes() == content_before
    assert meta_path.read_bytes() == meta_before


def test_existing_non_plaintext_project_folder_is_not_overwritten(tmp_path: Path) -> None:
    project = tmp_path / "demo-douyin-9x16"
    project.mkdir()
    (project / "draft_info.json").write_text("ENCRYPTED-10.1-TIMELINE", encoding="utf-8")
    (project / "draft_meta_info.json").write_text(
        json.dumps({"draft_id": "old-other-draft-id", "draft_name": "old"}),
        encoding="utf-8",
    )
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(_sheet(), tmp_path)

    assert _snapshot(tmp_path) == before
    assert not (project / "draft_content.json").exists()
    assert not (tmp_path / "root_meta_info.json").exists()


def test_existing_plaintext_project_with_different_id_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    project.mkdir()
    (project / "draft_content.json").write_text(
        json.dumps({"id": "old-other-draft-id"}), encoding="utf-8"
    )
    before = _snapshot(tmp_path)

    with pytest.raises(
        ValueError, match="already contains a different draft; choose another --draft-name"
    ):
        export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    assert _snapshot(tmp_path) == before


def test_root_meta_conflict_for_same_folder_is_refused(tmp_path: Path) -> None:
    root_meta = tmp_path / "root_meta_info.json"
    root_meta.write_text(
        json.dumps(
            {
                "all_draft_store": [
                    {
                        "draft_id": "old-other-draft-id",
                        "draft_name": "demo",
                        "draft_fold_path": str((tmp_path / "demo").resolve()),
                    }
                ],
                "draft_ids": ["old-other-draft-id"],
                "root_path": str(tmp_path.resolve()),
            }
        ),
        encoding="utf-8",
    )
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="different draft"):
        export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    assert _snapshot(tmp_path) == before
    assert not (tmp_path / "demo").exists()


def test_root_meta_has_no_duplicate_entries_for_the_same_folder(tmp_path: Path) -> None:
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")
    export_jianying_draft(_sheet(), tmp_path, draft_name="demo")

    data = _load(tmp_path / "root_meta_info.json")
    assert len(data["all_draft_store"]) == 1
    assert data["draft_ids"] == [data["all_draft_store"][0]["draft_id"]]
