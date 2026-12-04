"""Проверка готовности проекта к склейке и восстановление пропусков (общая для GUI и движка).

Перед запуском склейки все клипы монтажного плана должны иметь медиа:
видео в vid_img/, картинку в generated/ или файл, указанный в плане. Фоновые
стадии (сток) могут дописывать план — поэтому склейка ждёт их.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
MEDIA_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm") + IMAGE_EXTS


def load_plan(plan_path: Path) -> dict:
    if not plan_path.exists():
        raise FileNotFoundError(f"montage_plan.json not found: {plan_path}")
    data = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    return data.get("montage_plan", data)


def load_clips(project: Path) -> list:
    return load_plan(Path(project) / "montage_plan.json").get("clips", [])


def _generated_image(project: Path, clip_id: int) -> Optional[Path]:
    gen = project / "generated"
    for fmt in (f"{clip_id:03d}", str(clip_id)):
        for ext in IMAGE_EXTS:
            candidate = gen / f"{fmt}{ext}"
            if candidate.exists() and candidate.stat().st_size > 1000:
                return candidate
    return None


def clip_media_exists(project: Path, clip: dict) -> bool:
    clip_id = clip.get("id")
    if clip_id is None:
        return False
    vid = project / "vid_img"
    for fmt in (f"{int(clip_id):03d}", str(clip_id)):
        for ext in MEDIA_EXTS:
            candidate = vid / f"{fmt}{ext}"
            if candidate.exists() and candidate.stat().st_size > 1000:
                return True
    cf = clip.get("file")
    if cf:
        cfp = Path(cf)
        for candidate in ([cfp] if cfp.is_absolute() else [project / cfp, cfp]):
            if candidate.exists() and candidate.stat().st_size > 1000:
                return True
    return _generated_image(project, int(clip_id)) is not None


def fixed_mix_status(project: Path, plan: dict) -> str:
    if plan.get("source_mix_invalid"):
        return str(plan["source_mix_invalid"])
    if not plan.get("source_mix_quota"):
        return ""
    from units.source_quota import source_mix_error

    missing = [c["id"] for c in plan.get("clips", [])
               if c.get("mix_keep_source") and not clip_media_exists(project, c)]
    if missing:
        return f"Нет медиа для клипов с фиксированной долей: {missing[:12]}"
    return source_mix_error(plan)


def readiness(project: Path) -> tuple[bool, str]:
    """(готов ли, пояснение)."""
    project = Path(project)
    plan = load_plan(project / "montage_plan.json")
    clips = plan.get("clips", [])
    error = fixed_mix_status(project, plan)
    if error:
        return False, error
    if not clips:
        return False, "montage_plan has no clips"
    missing = []
    for clip in clips:
        cid = clip.get("id")
        if cid is None:
            continue
        if not clip_media_exists(project, clip):
            missing.append(int(cid))
    if missing:
        return False, f"Media missing for clips: {missing[:12]}"
    return True, f"ready ({len(clips)} clips)"


def static_backfill(project: Path, log: Callable[[str, str], None]) -> list[int]:
    """Закрыть оставшиеся пропуски ближайшей готовой картинкой и снять
    зависшие маркеры *_pending (конвейер завершён — их уже никто не снимет)."""
    project = Path(project)
    plan = load_plan(project / "montage_plan.json")
    clips = plan.get("clips", [])
    missing = [int(c["id"]) for c in clips
               if c.get("id") is not None and not c.get("mix_keep_source") and not clip_media_exists(project, c)]
    images = []
    for folder_name in ("generated", "vid_img"):
        folder = project / folder_name
        if not folder.is_dir():
            continue
        for candidate in folder.iterdir():
            if candidate.is_file() and candidate.suffix.lower() in IMAGE_EXTS and candidate.stem.isdigit():
                try:
                    if candidate.stat().st_size > 1000:
                        images.append((int(candidate.stem), candidate))
                except OSError:
                    continue
    recovered = []
    if missing and images:
        out = project / "generated"
        out.mkdir(parents=True, exist_ok=True)
        for clip_id in missing:
            src_id, src = min(images, key=lambda it: (abs(it[0] - clip_id), it[0] > clip_id, it[0]))
            target = out / f"{clip_id:03d}{src.suffix.lower()}"
            try:
                shutil.copy2(src, target)
            except OSError as exc:
                log(f"[ConcatFallback] #{clip_id}: {exc}", "ERROR")
                continue
            recovered.append(clip_id)
            log(f"[ConcatFallback] #{clip_id}: ближайший кадр #{src_id} / nearest still #{src_id}", "WARNING")
    plan_path = project / "montage_plan.json"
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        plan = data.get("montage_plan", data)
        cleared = []
        for clip in plan.get("clips", []):
            cid, src = clip.get("id"), clip.get("source")
            if cid is None or clip.get("mix_keep_source"):
                continue
            cid = int(cid)
            if plan.get("source_mix_quota") and cid in recovered:
                clip["source"] = "filler_photo"
                cleared.append(cid)
            elif src and src != "infographic" and not clip.get("mix_avoid_ai") and (
                cid in recovered or (src.endswith("_pending") and clip_media_exists(project, clip))
            ):
                clip.pop("source", None)
                cleared.append(cid)
        if cleared:
            plan_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"[ConcatFallback] cleared stale markers: {sorted(cleared)[:12]}", "WARNING")
            recovered = sorted(set(recovered) | set(cleared))
    except Exception as exc:  # noqa: BLE001
        log(f"[ConcatFallback] montage_plan.json: {exc}", "ERROR")
    return recovered


def wait_ready(project: Path, log: Callable[[str, str], None],
               cancel: Optional[Callable[[], bool]] = None, terminal: bool = True,
               timeout_s: Optional[float] = None) -> str:
    """Ждать готовности проекта; в конце конвейера — один раз подставить кадры."""
    project = Path(project)
    timeout_s = timeout_s or float(os.environ.get("BEGO_CONCAT_READY_TIMEOUT", "86400"))
    start = time.time()
    last_msg, last_log = None, 0.0
    tried_backfill = False
    while True:
        if cancel and cancel():
            raise RuntimeError("cancelled while waiting for project readiness")
        ready, msg = readiness(project)
        if ready:
            if last_msg is not None:
                log(f"[ConcatGuard] {msg}", "INFO")
            return msg
        now = time.time()
        if terminal and not tried_backfill:
            tried_backfill = True
            if static_backfill(project, log):
                ready, msg = readiness(project)
                if ready:
                    log(f"[ConcatGuard] ready after fallback: {msg}", "WARNING")
                    return msg
            raise RuntimeError(f"Concat cannot start: {msg}")
        if msg != last_msg or now - last_log >= 30:
            log(f"[ConcatGuard] waiting: {msg}", "INFO")
            last_msg, last_log = msg, now
        if now - start > timeout_s:
            raise RuntimeError(f"Concat readiness timeout: {msg}")
        time.sleep(3)


def load_project_config(project: Path) -> dict:
    """Слепок настроек первого запуска проекта (pipeline_config.json)."""
    path = Path(project) / "pipeline_config.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def upsert_project_mix(project: Path, values: dict) -> None:
    """Сохранить настройки состава при запуске новой режиссуры."""
    cfg = load_project_config(project)
    if not values and "source_mix" not in cfg:
        return
    cfg["source_mix"] = values
    path = Path(project) / "pipeline_config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def upsert_concat(project: Path, section: dict) -> None:
    """Записать секцию concat в pipeline_config.json проекта."""
    path = Path(project) / "pipeline_config.json"
    cfg = load_project_config(project)
    cfg["concat"] = section
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
