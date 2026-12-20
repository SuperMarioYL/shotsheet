"""Tests for the CSV and SRT exports and their CLI wiring."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from typer.testing import CliRunner

from shotsheet.cli import app
from shotsheet.render.exports import render_captions_srt, render_shotlist_csv
from shotsheet.schema import Camera, Caption, Movement, Platform, Shot, ShotSheet, ShotSize, Source


def _sheet() -> ShotSheet:
    return ShotSheet(
        source=Source(file="demo.mp4", duration_ms=10_000, fps=30.0, platform=Platform.DOUYIN),
        shots=[
            Shot(
                index=0,
                tc_in="00:00:00:00",
                tc_out="00:00:02:00",
                duration_ms=2000,
                shot_size=ShotSize.CLOSE_UP,
                camera=Camera.HANDHELD,
                movement=Movement.PUSH_IN,
                props=["杯子", "手"],
                scene="厨房",
                caption=Caption(text="开场就在厨房", in_ms=200, out_ms=1800),
            ),
            Shot(
                index=1,
                tc_in="00:00:02:00",
                tc_out="00:00:05:00",
                duration_ms=3000,
            ),
            Shot(
                index=2,
                tc_in="00:00:05:00",
                tc_out="00:00:10:00",
                duration_ms=5000,
                caption=Caption(text="她把杯子推过来", in_ms=5_200, out_ms=9_900),
            ),
        ],
    )


def test_csv_has_one_row_per_shot_with_description_and_caption() -> None:
    text = render_shotlist_csv(_sheet())

    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == [
        "index",
        "tc_in",
        "tc_out",
        "duration_ms",
        "shot_size",
        "camera",
        "movement",
        "props",
        "scene",
        "caption",
    ]
    assert rows[1] == [
        "0",
        "00:00:00:00",
        "00:00:02:00",
        "2000",
        "特写",
        "手持",
        "推",
        "杯子; 手",
        "厨房",
        "开场就在厨房",
    ]
    assert rows[2] == [
        "1",
        "00:00:02:00",
        "00:00:05:00",
        "3000",
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    assert rows[3][-1] == "她把杯子推过来"
    assert len(rows) == 4
    assert not text.startswith("\ufeff")


def test_srt_uses_caption_times_and_skips_shots_without_caption() -> None:
    text = render_captions_srt(_sheet())

    assert text == (
        "1\n"
        "00:00:00,200 --> 00:00:01,800\n"
        "开场就在厨房\n"
        "\n"
        "2\n"
        "00:00:05,200 --> 00:00:09,900\n"
        "她把杯子推过来\n"
    )
    assert not text.startswith("\ufeff")


def test_cli_export_writes_csv_and_srt_and_keeps_plain_export_unchanged(tmp_path: Path) -> None:
    sheet_path = tmp_path / "shots.json"
    sheet_path.write_text(_sheet().model_dump_json(indent=2), encoding="utf-8")
    csv_path = tmp_path / "out" / "shotlist.csv"
    srt_path = tmp_path / "out" / "captions.srt"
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
            "--csv",
            str(csv_path),
            "--srt",
            str(srt_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert csv_path.read_text(encoding="utf-8") == render_shotlist_csv(_sheet())
    assert srt_path.read_text(encoding="utf-8") == render_captions_srt(_sheet())
    assert f"csv -> {csv_path}" in result.output
    assert f"srt -> {srt_path}" in result.output

    plain_out = tmp_path / "plain-root"
    plain = CliRunner().invoke(
        app,
        [
            "export",
            str(sheet_path),
            "--jianying-dir",
            str(plain_out),
            "--draft-name",
            "cli-demo",
        ],
    )
    assert plain.exit_code == 0, plain.output
    assert "csv ->" not in plain.output
    assert "srt ->" not in plain.output
