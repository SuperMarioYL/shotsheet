"""Local FastAPI surface: serve the single-page UI, analyse one upload, save edits.

The server is intentionally small and local-only: it binds to 127.0.0.1 when
started through ``shotsheet serve``, accepts either a multipart upload or a
local path, and returns the sheet JSON plus a server-rendered shot table.

Two write paths matter for m2:

- ``POST /analyze`` runs the pipeline and stores the resulting sheet in a
  scratch ``shots.json``.
- ``POST /sheet/open`` loads an existing ``shots.json`` and points the editor at
  that file. ``PUT /sheet`` validates a complete sheet with the pydantic
  contract, re-runs the platform rules, and writes it back to the file named by
  the request's ``sheet_path``: the opened sheet when there is one, otherwise
  the scratch file. A stale ``sheet_path`` (another tab or analysis moved the
  target) returns 409 without touching either file. The web page calls it
  whenever an inline cell changes, so edits are saved immediately.

An API key pasted into the page travels only in the request body; the server
uses it for that call and never writes or echoes it.
"""

from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated
from warnings import catch_warnings, simplefilter

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from shotsheet.pipeline.analyze import AnalyzeError, analyze_video
from shotsheet.pipeline.describe import (
    DEFAULT_PROVIDER,
    PROVIDERS,
    describe_sheet,
    get_provider,
    require_api_key,
    vision_coverage,
)
from shotsheet.pipeline.rules import RuleReport, RulesError, apply_platform_rules
from shotsheet.render.shotlist_html import render_shot_table
from shotsheet.schema import CaptionBox, Platform, ShotSheet

WEB_DIR = Path(__file__).resolve().parent

app = FastAPI(
    title="ShotSheet",
    description="本地短视频拉片：镜头切分、视觉描述与平台规则校验。",
    docs_url=None,
    redoc_url=None,
)


class SheetTargetMismatch(RuntimeError):
    """A save named a target that is no longer the sheet this server edits."""

    def __init__(self, requested: str | None, current: Path) -> None:
        self.requested = requested
        self.current = current
        shown = requested or "未提供"
        super().__init__(
            f"分镜表目标已切换为 {current}，与请求携带的 sheet_path（{shown}）不一致；"
            "请重新打开或分析后再保存。"
        )


class SheetStore:
    """The one sheet the local page edits, persisted as JSON on disk.

    It starts on a process-lifetime temporary ``shots.json``. ``open`` points it
    at an existing sheet the user chose, so ``PUT /sheet`` writes edits back to
    that file. A new analysis always returns to a fresh temporary file, which
    keeps an opened user sheet from being overwritten by an unrelated run.

    A save must name the target it was editing. If another tab or a concurrent
    analysis has moved the store to a different file in the meantime, the save
    is refused instead of writing into the wrong sheet.
    """

    def __init__(self) -> None:
        self._dir = tempfile.TemporaryDirectory(prefix="shotsheet-sheets-")
        self._temp_path = Path(self._dir.name).resolve() / "shots.json"
        self._path = self._temp_path
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        with self._lock:
            return self._path

    def reset(self) -> None:
        """Return to the scratch file used for fresh analysis results."""
        with self._lock:
            self._path = self._temp_path

    def open(self, path: Path) -> Path:
        """Edit PATH from now on; the caller has already validated it."""
        with self._lock:
            self._path = path
        return path

    def save(self, sheet: ShotSheet, sheet_path: str | None) -> Path:
        payload = sheet.model_dump_json(indent=2) + "\n"
        with self._lock:
            target = self._path
            if sheet_path is None or Path(sheet_path).expanduser().resolve() != target.resolve():
                raise SheetTargetMismatch(sheet_path, target)
            self._write_locked(target, payload)
            return target

    def save_new_analysis(self, sheet: ShotSheet) -> Path:
        """Point at the scratch file and write a fresh analysis in one lock."""
        payload = sheet.model_dump_json(indent=2) + "\n"
        with self._lock:
            target = self._temp_path
            self._path = target
            self._write_locked(target, payload)
            return target

    @staticmethod
    def _write_locked(target: Path, payload: str) -> None:
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, target)


SHEET_STORE = SheetStore()


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", media_type="text/html")


@app.get("/config")
def config() -> dict[str, object]:
    """Expose provider availability so the page can disable vision without a key."""
    return {
        "default_provider": DEFAULT_PROVIDER,
        "providers": [
            {
                "id": provider.name,
                "label": provider.label,
                "model": provider.model,
                "api_key_env": provider.api_key_env,
                "available": bool(os.environ.get(provider.api_key_env)),
            }
            for provider in PROVIDERS.values()
        ],
    }


@app.post("/sheet/open")
def open_sheet(
    body: Annotated[dict, Body(description='{"path": "/path/to/shots.json"}')],
) -> JSONResponse:
    """Load an existing sheet and make it the file ``PUT /sheet`` writes to."""
    raw_path = str(body.get("path") or "").strip()
    if not raw_path:
        raise HTTPException(status_code=400, detail="请填写 shots.json 的路径。")

    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"找不到 {path}。")
    try:
        sheet = ShotSheet.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"不是可用的分镜表 JSON：{exc}") from exc

    try:
        report = apply_platform_rules(sheet)
    except RulesError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    opened = SHEET_STORE.open(path.resolve())
    return JSONResponse(_payload(report, warnings=[], sheet_path=opened))


@app.post("/analyze")
async def analyze_clip(
    file: Annotated[UploadFile | None, File(description="本地上传的视频文件")] = None,
    path: Annotated[str | None, Form(description="或本机视频路径")] = None,
    platform: Annotated[Platform, Form(description="目标平台")] = Platform.DOUYIN,
    vision: Annotated[bool | None, Form(description="是否调用视觉模型")] = None,
    transcribe: Annotated[bool, Form(description="是否本地转写字幕")] = False,
    provider: Annotated[str, Form(description="视觉 provider")] = DEFAULT_PROVIDER,
    api_key: Annotated[str | None, Form(description="页面粘贴的 Key，仅本次请求使用")] = None,
    caption_box: Annotated[
        str | None,
        Form(description="计划字幕区 top,bottom,left,right 百分比；留空用默认值"),
    ] = None,
    stream: Annotated[bool, Form(description="返回逐镜进度事件流")] = False,
) -> Response:
    """Analyse one clip and return the sheet, findings, warnings, and table HTML."""
    if file is None and not path:
        raise HTTPException(status_code=400, detail="请上传视频文件或提供本机路径。")

    box = _caption_box(caption_box)
    try:
        provider_config = get_provider(provider)
        pasted_key = (api_key or "").strip() or None
        key = pasted_key or os.environ.get(provider_config.api_key_env)
        vision_enabled = bool(key) if vision is None else vision
        if vision_enabled and not key:
            # Raises the exact ARK_API_KEY / DASHSCOPE_API_KEY message.
            _, key = require_api_key(provider)
    except AnalyzeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    initial_warnings: list[str] = []
    if not vision_enabled:
        if key:
            initial_warnings.append(
                "本次未开启视觉描述：没有视觉描述，景别、机位、运镜、道具、场景保持为空。"
            )
        else:
            initial_warnings.append(
                f"未设置 {provider_config.api_key_env}，本次没有视觉描述；"
                "景别、机位、运镜、道具、场景保持为空。"
            )

    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if file is not None:
        temp_dir = tempfile.TemporaryDirectory(prefix="shotsheet-")
        name = Path(file.filename or "upload.mp4").name
        if name in {"", ".", ".."}:
            name = "upload.mp4"
        target = Path(temp_dir.name) / name
        with target.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                handle.write(chunk)
    else:
        target = Path(path or "").expanduser()

    if stream:
        return StreamingResponse(
            _stream_analysis(
                target,
                platform=platform,
                vision=vision_enabled,
                transcribe=transcribe,
                provider=provider,
                api_key=key,
                caption_box=box,
                warnings=initial_warnings,
                cleanup=temp_dir,
            ),
            media_type="application/x-ndjson",
        )

    try:
        payload = _analyse(
            target,
            platform=platform,
            vision=vision_enabled,
            transcribe=transcribe,
            provider=provider,
            api_key=key,
            caption_box=box,
            warnings=initial_warnings,
        )
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()
    return JSONResponse(payload)


@app.put("/sheet")
def put_sheet(
    body: Annotated[dict, Body(description="完整 ShotSheet JSON 与 sheet_path")],
) -> JSONResponse:
    """Validate and persist an edited sheet, then return refreshed verdicts."""
    requested_path = body.get("sheet_path")
    if not isinstance(requested_path, str) or not requested_path.strip():
        raise HTTPException(
            status_code=409,
            detail="缺少 sheet_path：请先打开或分析一份分镜表，再保存改动。",
        )

    try:
        sheet = ShotSheet.model_validate(body)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise HTTPException(status_code=422, detail=details) from exc

    try:
        report = apply_platform_rules(sheet)
    except RulesError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        saved = SHEET_STORE.save(report.sheet, requested_path)
    except SheetTargetMismatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法写入 {SHEET_STORE.path}：{exc}") from exc
    return JSONResponse(_payload(report, warnings=[], sheet_path=saved))


def _analyse(
    video: Path,
    *,
    platform: Platform,
    vision: bool,
    transcribe: bool,
    provider: str,
    api_key: str | None,
    caption_box: CaptionBox | None,
    warnings: list[str],
    on_stage: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, object]:
    try:
        if on_stage is not None:
            on_stage("切分镜头与转写…")
        with catch_warnings(record=True) as caught:
            simplefilter("always")
            sheet = analyze_video(video, platform=platform, transcribe=transcribe)
        warnings.extend(str(item.message) for item in caught)
        if vision:
            if on_stage is not None:
                on_stage(f"视觉描述（{len(sheet.shots)} 镜）…")
            sheet = describe_sheet(
                sheet,
                video,
                provider=provider,
                api_key=api_key,
                progress=on_progress,
            )
            covered, total = vision_coverage(sheet)
            if covered < total:
                warnings.append(
                    f"视觉覆盖 {covered}/{total} 镜；未覆盖镜头的字段为空，详见服务端日志。"
                )
        if on_stage is not None:
            on_stage("按平台规则校验…")
        if caption_box is not None:
            sheet = sheet.with_caption_box(caption_box)
        report = apply_platform_rules(sheet)
    except (AnalyzeError, RulesError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # unexpected decoder/library failures still get a clean message
        raise HTTPException(status_code=500, detail=f"分析失败：{exc}") from exc

    # A new analysis is a scratch result: never overwrite a sheet the user
    # explicitly opened for editing.
    sheet_path = SHEET_STORE.save_new_analysis(report.sheet)
    return _payload(report, warnings, sheet_path=sheet_path)


def _payload(report: RuleReport, warnings: list[str], *, sheet_path: Path) -> dict[str, object]:
    return {
        "sheet": report.sheet.model_dump(mode="json"),
        "violations": [violation.as_dict() for violation in report.violations],
        "warnings": warnings,
        "table_html": render_shot_table(report.sheet, report.violations, editable=True),
        "sheet_path": str(sheet_path),
    }


def _caption_box(value: str | None) -> CaptionBox | None:
    """Parse an optional ``top,bottom,left,right`` form value into a caption box."""
    if value is None or not value.strip():
        return None
    try:
        return CaptionBox.from_csv(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _stream_analysis(
    video: Path,
    *,
    platform: Platform,
    vision: bool,
    transcribe: bool,
    provider: str,
    api_key: str | None,
    caption_box: CaptionBox | None,
    warnings: list[str],
    cleanup: tempfile.TemporaryDirectory[str] | None,
) -> Iterator[str]:
    """Run the pipeline in a worker thread and yield NDJSON progress events."""
    events: queue.Queue[dict[str, object] | None] = queue.Queue()

    def emit(event: dict[str, object]) -> None:
        events.put(event)

    def stage(text: str) -> None:
        emit({"type": "stage", "text": text})

    def progress(done: int, total: int) -> None:
        emit({"type": "progress", "done": done, "total": total})

    def work() -> None:
        try:
            payload = _analyse(
                video,
                platform=platform,
                vision=vision,
                transcribe=transcribe,
                provider=provider,
                api_key=api_key,
                caption_box=caption_box,
                warnings=list(warnings),
                on_stage=stage,
                on_progress=progress,
            )
            emit({"type": "done", **payload})
        except HTTPException as exc:
            emit({"type": "error", "detail": str(exc.detail)})
        finally:
            if cleanup is not None:
                cleanup.cleanup()
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    while True:
        event = events.get()
        if event is None:
            break
        yield json.dumps(event, ensure_ascii=False) + "\n"
