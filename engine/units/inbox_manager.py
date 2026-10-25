"""
Модуль очереди проектов - обработка аудиофайлов из pipeline_queue
"""
from __future__ import annotations

import os
import stat
import shutil
from pathlib import Path
from typing import Dict, Any
from datetime import datetime
import json

from units.text_io_utils import read_user_text
from tqdm import tqdm


SUPPORTED_INPUT_EXTENSIONS = [
    '.wav', '.mp3', '.flac', '.m4a', '.aac',
    '.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v',
]


# ============================================================================
# ЛОГИРОВАНИЕ ПРОГОНА ПРОЕКТА
# ============================================================================

def append_run_log(project_dir: Path, project_name: str, stage: str, params: dict) -> None:
    """Дописывает запись о выполненном этапе в {project_name}_run_log.txt."""
    log_path = project_dir / f'{project_name}_run_log.txt'
    lines = [
        '',
        '=' * 72,
        f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {stage}',
        '=' * 72,
    ]
    for k, v in params.items():
        lines.append(f'  {k:<22}{v}')
    lines.append('')
    with open(log_path, 'a', encoding='utf-8', errors='replace') as f:
        f.write('\n'.join(lines) + '\n')


# ============================================================================
# ВАЛИДАЦИЯ ВХОДНЫХ ДАННЫХ
# ============================================================================

def validate_audio_file(audio_file: Path) -> tuple[bool, str]:
    """
    Проверка аудиофайла перед обработкой
    
    Args:
        audio_file: Путь к аудиофайлу
    
    Returns:
        (успех, сообщение)
    """
    if not audio_file.exists():
        return False, f"Аудиофайл не найден: {audio_file}"
    
    if not audio_file.is_file():
        return False, f"Не является файлом: {audio_file}"
    
    if audio_file.suffix.lower() not in SUPPORTED_INPUT_EXTENSIONS:
        return False, f"Неподдерживаемый формат: {audio_file.suffix}. Поддерживаются: {', '.join(SUPPORTED_INPUT_EXTENSIONS)}"
    
    return True, f"✓ Аудиофайл валиден: {audio_file}"


def validate_ready_dir(ready_dir: Path) -> tuple[bool, str]:
    """
    Проверка папки pipeline_queue
    
    Args:
        ready_dir: Путь к папке
    
    Returns:
        (успех, сообщение)
    """
    if not ready_dir.exists():
        return False, f"Папка не найдена: {ready_dir}"
    
    if not ready_dir.is_dir():
        return False, f"Не является папкой: {ready_dir}"
    
    return True, f"✓ Папка валидна: {ready_dir}"


def validate_projects_dir(projects_dir: Path) -> tuple[bool, str]:
    """
    Проверка папки projects
    
    Args:
        projects_dir: Путь к папке
    
    Returns:
        (успех, сообщение)
    """
    if not projects_dir.exists():
        # Пытаемся создать
        try:
            projects_dir.mkdir(parents=True, exist_ok=True)
            return True, f"✓ Папка создана: {projects_dir}"
        except Exception as e:
            return False, f"Не удалось создать папку: {projects_dir}. Ошибка: {e}"
    
    if not projects_dir.is_dir():
        return False, f"Не является папкой: {projects_dir}"
    
    return True, f"✓ Папка валидна: {projects_dir}"


def validate_style_guide(style_guide: Path) -> tuple[bool, str]:
    """
    Проверка style guide
    
    Args:
        style_guide: Путь к файлу
    
    Returns:
        (успех, сообщение)
    """
    if style_guide is None:
        return False, "Style guide не найден"
    
    if not style_guide.exists():
        return False, f"Style guide не найден: {style_guide}"
    
    if not style_guide.is_file():
        return False, f"Не является файлом: {style_guide}"
    
    return True, f"✓ Style guide валиден: {style_guide}"



# Сколько символов имени аудио берём в название проекта.
#
# Имя папки проекта раньше повторяло имя файла целиком, а в Windows полный путь
# ограничен 260 символами. У пользователя с заголовком ролика на 74 символа
# («EL TERREMOTO DE COLOMBIA DEJA 289 MUERTOS…») путь до временного файла Pass 2
# вырос до 272 и пайплайн упал на ровном месте: система в такой ситуации отвечает
# не «слишком длинно», а «файл не найден» (жалоба 29.08). Ограничение снимает
# корень: внутрь папки помещаются и промпты, и служебные файлы стадий.
#
# 60 символов + метка времени дают имя ~74, путь до папки проекта ~135 — на файлы
# внутри остаётся больше сотни символов запаса.
PROJECT_NAME_MAX_AUDIO = 60


def _short_audio_name(audio_name: str) -> str:
    """Имя аудио для названия проекта — обрезанное до разумной длины.

    Режем по границе слова, если она рядом: «…CASAS DESTRUI» выглядит хуже, чем
    «…9.000 CASAS». Точка отсечения ищется в последней четверти обрезка.
    """
    if len(audio_name) <= PROJECT_NAME_MAX_AUDIO:
        return audio_name
    cut = audio_name[:PROJECT_NAME_MAX_AUDIO]
    space = cut.rfind(' ')
    if space >= int(PROJECT_NAME_MAX_AUDIO * 0.75):
        cut = cut[:space]
    return cut.rstrip(' _-.')


def get_project_name(audio_file: Path, style_guide: Path) -> str:
    """
    Сформировать имя проекта: {audio}_{style}_{YYYYMMDD_HHmm}

    Args:
        audio_file: Путь к аудиофайлу
        style_guide: Путь к style guide

    Returns:
        Имя проекта
    """
    ts = datetime.now().strftime('%Y%m%d_%H%M')
    audio_name = _short_audio_name(audio_file.stem)
    sg_name = style_guide.stem

    if sg_name.upper().startswith('SG_ALL'):
        # SG_ALL_ужасы → ужасы, SG_ALL → (no mark)
        parts = sg_name.split('_', 2)
        mark = parts[2] if len(parts) > 2 else ''
        if mark:
            return f"{audio_name}_{mark}_{ts}"
        else:
            return f"{audio_name}_{ts}"

    # Individual style guide — just audio name + timestamp
    return f"{audio_name}_{ts}"


def create_project_folder(audio_file: Path, projects_dir: Path, style_guide: Path = None) -> Path:
    """
    Создать папку проекта и скопировать в неё аудиофайл

    Args:
        audio_file: Путь к аудиофайлу
        projects_dir: Путь к папке projects
        style_guide: Путь к style guide (опционально, для формирования имени проекта)

    Returns:
        Путь к папке проекта
    """
    # Название проекта
    if style_guide:
        project_name = get_project_name(audio_file, style_guide)
    else:
        # Та же обрезка, что и в get_project_name: без неё ветка «без стайлгайда»
        # снова собирала бы имя из полного заголовка ролика.
        project_name = (f"{_short_audio_name(audio_file.stem)}_"
                        f"{datetime.now().strftime('%Y%m%d_%H%M')}")

    # Папка проекта
    project_dir = projects_dir / project_name

    # Создание папки проекта и папок для кадров и видео
    project_dir.mkdir(parents=True, exist_ok=True)
    (project_dir / 'vid_img').mkdir(exist_ok=True)
    (project_dir / 'generated').mkdir(exist_ok=True)

    # Пустой файл для single_prompt режима (заполняется вручную при необходимости)
    sp = project_dir / 'single_prompt.txt'
    if not sp.exists():
        sp.write_text('', encoding='utf-8')

    # Копирование аудиофайла (НЕ перемещение! чтобы не потерять файл)
    dest_audio = project_dir / audio_file.name
    shutil.copy2(str(audio_file), str(dest_audio))

    # Проверка что аудио скопировано
    if not dest_audio.exists():
        raise RuntimeError(f"Не удалось скопировать аудиофайл в {dest_audio}")

    # pipeline_config.json — слепок настроек первого запуска проекта.
    # Используется Finalize Stage при ресюме чтобы восстановить vislide_interval,
    # intro_block_duration и другие параметры, которые иначе теряются при закрытии GUI.
    # См. changelog_20260524_*.md и begoframe.py:_load_project_config.
    _cfg_json = os.environ.get('BEGO_PIPELINE_CONFIG_JSON', '')
    if _cfg_json:
        try:
            import json as _json
            _cfg = _json.loads(_cfg_json)
            _cfg_path = project_dir / 'pipeline_config.json'
            # Не перезаписываем если файл уже существует (защита от случайного override)
            if not _cfg_path.exists():
                _cfg['created_at'] = datetime.now().isoformat()
                _cfg_path.write_text(_json.dumps(_cfg, indent=2, ensure_ascii=False),
                                     encoding='utf-8')
        except Exception as _e:
            # Не валим пайплайн если конфиг битый — это вспомогательный файл
            print(f"  [pipeline_config] warning: failed to write — {_e}")

    return project_dir


def copy_single_prompt(project_dir, source) -> bool:
    """Положить файл общего промпта видео в проект как single_prompt.txt.

    Его читают все пути видео (конвейер, «Видео» и «Довести проект» в Панели управления).
    `source` пустой или файла нет — ничего не делаем (остаётся прежняя копия проекта).
    """
    if not source or not Path(source).is_file():
        return False
    target = Path(project_dir) / 'single_prompt.txt'
    if Path(source).resolve() != target.resolve():
        shutil.copy2(str(source), str(target))
    print(f"   [OK] single_prompt.txt ({Path(source).name})")
    return True


def setup_project(audio_file: Path, ready_dir: Path, projects_dir: Path, concat_script: Path, style_guide: Path = None) -> Dict[str, Any]:
    """
    Полная настройка проекта с валидацией

    Args:
        audio_file: Путь к аудиофайлу
        ready_dir: Папка pipeline_queue
        projects_dir: Папка projects
        concat_script: Путь к assemble.py
        style_guide: Стайлгайд, выбранный в «Конвейере» (None — проект без режиссуры)

    Returns:
        Информация о проекте

    Raises:
        FileNotFoundError: Аудиофайл не найден
        ValueError: Неподдерживаемый формат
        NotADirectoryError: Папка не найдена
    """
    # ВАЛИДАЦИЯ ВХОДНЫХ ДАННЫХ
    # 1. Проверка аудиофайла
    is_valid, msg = validate_audio_file(audio_file)
    if not is_valid:
        raise FileNotFoundError(msg)

    # 2. Проверка папок
    is_valid, msg = validate_ready_dir(ready_dir)
    if not is_valid:
        raise NotADirectoryError(msg)

    is_valid, msg = validate_projects_dir(projects_dir)
    if not is_valid:
        raise NotADirectoryError(msg)

    # 3. Проверка concat_script
    if not concat_script.exists():
        raise FileNotFoundError(f"Скрипт склейки не найден: {concat_script}")

    # Формируем имя проекта
    if style_guide:
        project_name = get_project_name(audio_file, style_guide)
    else:
        # Та же обрезка, что и в get_project_name: без неё ветка «без стайлгайда»
        # снова собирала бы имя из полного заголовка ролика.
        project_name = (f"{_short_audio_name(audio_file.stem)}_"
                        f"{datetime.now().strftime('%Y%m%d_%H%M')}")

    print(f"\nСоздание проекта: {project_name}")
    print("="*60)

    # 4. Проверка style guide
    is_valid, msg = validate_style_guide(style_guide)
    if not is_valid:
        print(f"   ⚠️  {msg}")
        print("      Выберите стайлгайд в «Конвейере»")
    else:
        print(f"   [OK] Style guide: {style_guide.name}")

    # Создание папки и перемещение аудио
    project_dir = create_project_folder(audio_file, projects_dir, style_guide)
    print(f"   [OK] Папка: {project_dir}")
    print(f"   [OK] Аудиофайл перемещён: {audio_file.name}")

    # Копирование style guide в папку проекта
    if style_guide and style_guide.exists():
        # Имя файла: {project}_style_{дата}.txt
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        style_filename = f'{project_name}_style_{timestamp}.txt'
        dest_style = project_dir / style_filename
        shutil.copy2(str(style_guide), str(dest_style))
        print(f"   [OK] {style_filename}")

    # Обложка ролика: первый кадр начнётся с неё же, только ожившей.
    # Карта «имя аудиофайла → путь к обложке»: обложка ОДНА на файл (печём её
    # первым кадром, испечь можно только одну), поэтому карта, а не папка.
    _cover_map_raw = os.environ.get('BEGO_COVER_MAP', '')
    if _cover_map_raw:
        try:
            _cover_src = (json.loads(_cover_map_raw) or {}).get(audio_file.name, '')
            if _cover_src and Path(_cover_src).exists():
                # Расширение сохраняем: обложка едет в i2v как есть, а движок
                # разборчив к формату.
                _cover_ext = Path(_cover_src).suffix.lower() or '.png'
                if _cover_ext not in ('.png', '.jpg', '.jpeg', '.webp'):
                    _cover_ext = '.png'
                shutil.copy2(_cover_src, str(project_dir / f'cover{_cover_ext}'))
                print(f"   [OK] cover{_cover_ext} ({Path(_cover_src).name})")
        except Exception as _ce:
            print(f"   [WARN] cover_map: {_ce}")

    # Копирование single_prompt.txt (для режима видеогенерации single в GUI)
    copy_single_prompt(project_dir, os.environ.get('SINGLE_PROMPT_FILE', ''))

    # Вспомогательные .bat/.py в папку проекта не копируются: всем управляет BegoFrame.

    # Сохранение информации о проекте
    project_info = {
        'name': project_name,
        'audio_file': str(project_dir / audio_file.name),
        'style_guide': str(dest_style) if style_guide and style_guide.exists() else None,
        'project_dir': str(project_dir),
        'transcription': str(project_dir / 'transcription.json'),
        'montage_plan': str(project_dir / 'montage_plan.json'),
        # prompts файл будет создан позже (имя зависит от даты)
        'prompts': None,  # Будет обновлено после director
    }

    return project_info


