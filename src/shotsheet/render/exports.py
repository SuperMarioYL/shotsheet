"""Text exports for a ShotSheet: the editor-facing CSV and an SRT caption file.

The CSV is a flat, one-row-per-shot table for editors; the SRT contains one cue
per shot that has a caption. Both are plain UTF-8 without a BOM so they diff and
import cleanly.
"""

from __future__ import annotations

import csv
import io

from shotsheet.schema import ShotSheet

CSV_HEADER = (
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
)


def render_shotlist_csv(sheet: ShotSheet) -> str:
    """Render SHEET as a one-row-per-shot CSV table."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for shot in sheet.shots:
        writer.writerow(
            (
                shot.index,
                shot.tc_in,
                shot.tc_out,
                shot.duration_ms,
                shot.shot_size.value if shot.shot_size else "",
                shot.camera.value if shot.camera else "",
                shot.movement.value if shot.movement else "",
                "; ".join(shot.props),
                shot.scene or "",
                shot.caption.text if shot.caption else "",
            )
        )
    return buffer.getvalue()


def _srt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def render_captions_srt(sheet: ShotSheet) -> str:
    """Render SHEET's captions as SRT; shots without a caption are skipped."""
    cues: list[str] = []
    for shot in sheet.shots:
        if shot.caption is None or not shot.caption.text.strip():
            continue
        cues.append(
            "\n".join(
                (
                    str(len(cues) + 1),
                    f"{_srt_timestamp(shot.caption.in_ms)} --> "
                    f"{_srt_timestamp(shot.caption.out_ms)}",
                    shot.caption.text.strip(),
                )
            )
        )
    return "\n\n".join(cues) + ("\n" if cues else "")
