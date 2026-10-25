"""
i2v_overrides.py — подмена промптов оживления (i2v) поверх промптов сцен.

Общая для всех видеопровайдеров: VeoNonStop и CinAI оживляют одни и те же кадры,
и настройки «Конвейера» должны действовать одинаково. Раньше эта логика жила
внутри veo_motion, и при видео через CinAI промпт обложки молча не применялся.

  * обложка — свой промпт оживления для клипа-обложки (units/cover_opener).
"""
from __future__ import annotations

import logging
from pathlib import Path


def apply_i2v_prompt_overrides(project_path: Path, prompts_map: dict, mode: str) -> None:
    """Подменяет промпты в `prompts_map` на месте (только для i2v)."""
    project_path = Path(project_path)
    # Обложка: свой промпт вместо промпта сцены.
    if mode == 'i2v':
        try:
            from units import cover_opener as cover_hook

            _cover_id = cover_hook.cover_clip_id(project_path)
            if _cover_id is not None and _cover_id in prompts_map:
                _cover_prompt = cover_hook.prompt_for()
                if _cover_prompt:
                    prompts_map[_cover_id] = _cover_prompt
                    print(f"  [Обложка] клип {_cover_id:03d} оживляем режимом "
                          f"«{cover_hook.mode_name()}»")
                    logging.info("Cover hook: клип %s, режим %s",
                                 _cover_id, cover_hook.hook_mode())
                else:
                    # Шаблонов нет — кадр останется статикой, это не повод
                    # ронять стадию.
                    print("  [Обложка] шаблоны не найдены "
                          "(agent/prompts/cover_hook_prompts.txt) — кадр "
                          "останется статичной обложкой")
        except Exception as _cover_exc:                     # noqa: BLE001
            logging.warning("Cover hook: промпт не подставлен (%s)", _cover_exc)
