#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OziExplorer Waypoint Builder.

Десктопное приложение (только стандартная библиотека Python + tkinter/ttk)
для ведения файла путевых точек OziExplorer Waypoint File Version 1.1:
выбор/создание файла, быстрый ввод координат, редактирование точек,
выбор цвета плашки, запуск OziExplorer с файлом и добавление точек в уже
запущенный OziExplorer через OziAPI.dll.

Запуск:
    python ozi_wpt_builder.py
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------

APP_TITLE = "OziExplorer — быстрый ввод путевых точек"
# При выпуске новой версии поднимите APP_VERSION и добавьте запись в CHANGELOG.md.
APP_VERSION = "1.1.1"
WPT_FILE_HEADER = "OziExplorer Waypoint File Version 1.1"
DEFAULT_DATUM = "WGS 84"
DEFAULT_ENCODING = "cp1251"
# Цвет плашки (фона) точки по умолчанию — жёлтый, как в OziExplorer.
DEFAULT_POINT_COLOR = "#FFFF00"
MAP_DISPLAY_FORMAT = 3

POINT_COLOR_CHOICES: tuple[tuple[str, str], ...] = (
    ("Красный", "#FF0000"),
    ("Жёлтый", "#FFFF00"),
    ("Зелёный", "#00FF00"),
    ("Синий", "#1B72D1"),
    ("Чёрный", "#000000"),
    ("Белый", "#FFFFFF"),
    ("Оранжевый", "#FFA500"),
)
POINT_COLOR_BY_LABEL: Dict[str, str] = dict(POINT_COLOR_CHOICES)
POINT_COLOR_LABELS: Dict[str, str] = {
    color: label for label, color in POINT_COLOR_CHOICES
}


def app_window_title(file_name: Optional[str] = None) -> str:
    """Заголовок главного окна с текущей версией приложения."""
    title = f"{APP_TITLE} v{APP_VERSION}"
    if file_name:
        title = f"{title} — {file_name}"
    return title


DATUMS: tuple[str, ...] = (
    "WGS 84",
    "Pulkovo 1942 (1)",
    "Pulkovo 1942 (2)",
    "Pulkovo 1942 (Russia)",
    "SK-42",
    "PZ-90",
    "PZ-90.02",
    "PZ-90.11",
    "GSK-2011",
    "ED50",
    "NAD83",
)

ENCODINGS: tuple[str, ...] = ("cp1251", "utf-8", "cp866", "latin1")

FORMAT_DD = "DD.dddddd°"
FORMAT_DDM = "DD° MM.mmmm'"
FORMAT_DMS = "DD° MM' SS.sss\""
FORMAT_LABELS: tuple[str, ...] = (FORMAT_DD, FORMAT_DDM, FORMAT_DMS)
FORMAT_TO_MODE: Dict[str, str] = {
    FORMAT_DD: "DD",
    FORMAT_DDM: "DDM",
    FORMAT_DMS: "DMS",
}

MONO_FONT_FAMILY = "Consolas"
HEMI_FONT_SIZE = 32
BIG_FONT_SIZE = 32
BIG_FONT: tuple[str, int] = (MONO_FONT_FAMILY, BIG_FONT_SIZE)

EMPTY_FRACTION_HINT = "Незаполненные дробные разряды считаются нулями."

OZI_EXE_ENV = "OZI_EXPLORER_EXE"
DEFAULT_OZI_EXE = r"C:\OziExplorer\OziExp.exe"
OZI_EXE_CANDIDATES: tuple[str, ...] = (
    DEFAULT_OZI_EXE,
    r"C:\Program Files\OziExplorer\OziExp.exe",
    r"C:\Program Files (x86)\OziExplorer\OziExp.exe",
)

OZI_API_DLL_NAME = "OziAPI.dll"
OZI_API_ENV = "OZIAPI_DLL"
OZI_API_DOWNLOAD_URL = "https://www.oziexplorer4.com/oziapi/oziapi.html"
OZI_API_TIMEOUT_MS = 5000

DEFAULT_WAYPOINT_FIELDS: tuple[str, ...] = (
    "1",  # 1 - номер
    "",  # 2 - имя
    "0",  # 3 - широта
    "0",  # 4 - долгота
    "0",  # 5 - дата
    "1",  # 6 - символ
    "1",  # 7 - статус
    "3",  # 8 - формат отображения (Map Display Format)
    "0",  # 9 - цвет переднего плана
    "65535",  # 10 - цвет фона
    "",  # 11 - описание
    "0",  # 12 - направление указателя
    "0",  # 13 - формат Garmin
    "0",  # 14 - дистанция приближения
    "-777",  # 15 - высота
    "6",  # 16 - размер шрифта
    "0",  # 17 - стиль шрифта
    "17",  # 18 - размер символа
    "0",  # 19 - позиция символа приближения
    "0",  # 20 - время приближения
    "0",  # 21 - приближение/маршрут
    "",  # 22 - вложение
    "",  # 23 - вложение приближения
    "",  # 24 - символ приближения
)

CYRILLIC_COMMON = set(
    "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя"
)

CONFIG_FILE = (
    Path(os.getenv("APPDATA") or Path.home()) / "OziWptBuilder" / "config.json"
)


# ---------------------------------------------------------------------------
# Модель данных и чистые функции формирования файла
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Waypoint:
    """Одна путевая точка; color — цвет плашки (фона) в #RRGGBB."""

    name: str
    latitude: float
    longitude: float
    datum: str
    description: str
    color: str = DEFAULT_POINT_COLOR
    raw_fields: tuple[str, ...] = ()


class CoordinateError(ValueError):
    """Ошибка введённых координат."""


class OziApiError(RuntimeError):
    """Не удалось выполнить операцию через OziAPI.dll."""


class OziLaunchError(RuntimeError):
    """Не удалось запустить OziExplorer."""


def sanitize_wpt_text(value: Any, comma_replacement: str = ";") -> str:
    """
    Подготавливает текст для неэкранированного CSV-поля OziExplorer.

    Запятые запрещены в текстовых полях .wpt, поэтому заменяем их.
    Переводы строк и табуляции также недопустимы в одной записи.
    """
    text = "" if value is None else str(value)
    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    text = text.replace("\t", " ").replace("\x00", "")
    text = text.replace(",", comma_replacement)
    return text.strip()


def format_coordinate_dd(value: float) -> str:
    """Форматирует десятичные градусы для таблицы и файла .wpt."""
    if abs(value) < 0.0000005:
        value = 0.0
    return f"{value:.6f}"


def normalize_hex_color(value: Any) -> str:
    """Приводит цвет к виду #RRGGBB."""
    text = str(value).strip().lstrip("#")
    if len(text) == 3 and all(ch in "0123456789abcdefABCDEF" for ch in text):
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in text):
        return DEFAULT_POINT_COLOR
    return "#" + text.upper()


def point_color_label(value: Any) -> str:
    """Человекочитаемое название цвета или строка для нестандартного цвета."""
    color = normalize_hex_color(value)
    return POINT_COLOR_LABELS.get(color, f"Другой ({color})")


def hex_to_ozi_color(value: str) -> int:
    """#RRGGBB -> TColor OziExplorer (0x00BBGGRR)."""
    color = normalize_hex_color(value).lstrip("#")
    red = int(color[0:2], 16)
    green = int(color[2:4], 16)
    blue = int(color[4:6], 16)
    return red | (green << 8) | (blue << 16)


def ozi_color_to_hex(value: Any) -> str:
    """TColor OziExplorer (0x00BBGGRR) -> #RRGGBB."""
    try:
        color = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_POINT_COLOR
    color &= 0xFFFFFF
    red = color & 0xFF
    green = (color >> 8) & 0xFF
    blue = (color >> 16) & 0xFF
    return f"#{red:02X}{green:02X}{blue:02X}"


def tint_hex_color(value: str, factor: float = 0.82) -> str:
    """Светлый вариант цвета для фона строки таблицы."""
    color = normalize_hex_color(value).lstrip("#")
    red = int(color[0:2], 16)
    green = int(color[2:4], 16)
    blue = int(color[4:6], 16)
    red = round(red + (255 - red) * factor)
    green = round(green + (255 - green) * factor)
    blue = round(blue + (255 - blue) * factor)
    return f"#{red:02X}{green:02X}{blue:02X}"


def waypoint_foreground_color(waypoint: Waypoint) -> int:
    """Цвет текста (foreground) точки из исходной записи .wpt."""
    if len(waypoint.raw_fields) > 8:
        try:
            return int(waypoint.raw_fields[8].strip())
        except ValueError:
            pass
    return 0


def waypoint_identity_matches(
    waypoint: Waypoint,
    name: str,
    latitude: float,
    longitude: float,
) -> bool:
    """Полное совпадение названия и координат (с точностью файла)."""
    return (
        waypoint.name.strip() == name.strip()
        and format_coordinate_dd(waypoint.latitude) == format_coordinate_dd(latitude)
        and format_coordinate_dd(waypoint.longitude) == format_coordinate_dd(longitude)
    )


def _waypoint_record_fields(
    waypoint: Waypoint,
    index: int,
) -> List[str]:
    fields = (
        list(waypoint.raw_fields)
        if waypoint.raw_fields
        else list(DEFAULT_WAYPOINT_FIELDS)
    )
    if len(fields) < len(DEFAULT_WAYPOINT_FIELDS):
        fields.extend(DEFAULT_WAYPOINT_FIELDS[len(fields) :])

    fields[0] = str(index)
    fields[1] = sanitize_wpt_text(waypoint.name) or f"WP_{index:03d}"
    fields[2] = format_coordinate_dd(waypoint.latitude)
    fields[3] = format_coordinate_dd(waypoint.longitude)
    fields[7] = str(MAP_DISPLAY_FORMAT)
    fields[9] = str(hex_to_ozi_color(waypoint.color))
    fields[10] = sanitize_wpt_text(waypoint.description)
    return fields


APP_MERGE_FIELDS = frozenset({1, 2, 3, 9, 10})


def waypoint_merge_key(waypoint: Waypoint) -> tuple[str, str, str]:
    """Ключ сопоставления точки при объединении с внешними изменениями."""
    return (
        waypoint.name.strip(),
        format_coordinate_dd(waypoint.latitude),
        format_coordinate_dd(waypoint.longitude),
    )


def _index_waypoint_occurrences(
    waypoints: Sequence[Waypoint],
) -> Dict[tuple[str, str, str, int], Waypoint]:
    counts: Dict[tuple[str, str, str], int] = {}
    indexed: Dict[tuple[str, str, str, int], Waypoint] = {}
    for waypoint in waypoints:
        base = waypoint_merge_key(waypoint)
        occurrence = counts.get(base, 0)
        counts[base] = occurrence + 1
        indexed[(base[0], base[1], base[2], occurrence)] = waypoint
    return indexed


def _canonical_waypoint_fields(waypoint: Waypoint) -> tuple[str, ...]:
    return tuple(field.strip() for field in _waypoint_record_fields(waypoint, 0))


def waypoint_snapshot_signature(
    waypoints: Sequence[Waypoint],
) -> tuple[tuple[str, ...], ...]:
    """Снимок точек для сравнения с файлом без учёта форматирования."""
    return tuple(_canonical_waypoint_fields(waypoint) for waypoint in waypoints)


def waypoint_from_fields(fields: Sequence[str], datum: str) -> Waypoint:
    values = list(fields)
    if len(values) < len(DEFAULT_WAYPOINT_FIELDS):
        values.extend(DEFAULT_WAYPOINT_FIELDS[len(values) :])
    values[0] = "0"
    values[7] = str(MAP_DISPLAY_FORMAT)
    try:
        latitude = float(values[2].strip())
        longitude = float(values[3].strip())
    except ValueError as exc:
        raise ValueError(
            "Некорректные координаты в объединённой записи точки."
        ) from exc
    return Waypoint(
        name=values[1].strip(),
        latitude=latitude,
        longitude=longitude,
        datum=datum,
        description=values[10].strip(),
        color=ozi_color_to_hex(values[9]),
        raw_fields=tuple(values),
    )


def _merge_waypoint_records(
    base: tuple[str, ...],
    local: tuple[str, ...],
    remote: tuple[str, ...],
) -> tuple[str, ...]:
    merged = list(local)
    for index in range(1, len(merged)):
        if index == 7:
            continue
        local_value = local[index]
        base_value = base[index]
        remote_value = remote[index]
        if local_value == base_value:
            merged[index] = remote_value
        elif remote_value == base_value:
            merged[index] = local_value
        elif local_value == remote_value:
            merged[index] = local_value
        elif index in APP_MERGE_FIELDS:
            merged[index] = local_value
        else:
            merged[index] = remote_value
    merged[0] = "0"
    merged[7] = str(MAP_DISPLAY_FORMAT)
    return tuple(merged)


def merge_waypoint_lists(
    base: Sequence[Waypoint],
    local: Sequence[Waypoint],
    remote: Sequence[Waypoint],
    datum: str,
) -> List[Waypoint]:
    """
    Объединяет точки по трём состояниям: база, текущая таблица, файл на диске.

    Новые точки из файла сохраняются, внешние изменения параметров
    переносятся в таблицу. Если одна сторона удалила точку, а другая
    изменила её, изменённая точка сохраняется.
    """
    base_index = _index_waypoint_occurrences(base)
    local_index = _index_waypoint_occurrences(local)
    remote_index = _index_waypoint_occurrences(remote)

    result_by_key: Dict[tuple[str, str, str, int], Waypoint] = {}
    for key in set(local_index) | set(remote_index):
        base_waypoint = base_index.get(key)
        local_waypoint = local_index.get(key)
        remote_waypoint = remote_index.get(key)

        if base_waypoint is None:
            if local_waypoint is not None:
                result_by_key[key] = local_waypoint
            elif remote_waypoint is not None:
                result_by_key[key] = replace(remote_waypoint, datum=datum)
            continue

        base_record = _canonical_waypoint_fields(base_waypoint)
        local_record = (
            _canonical_waypoint_fields(local_waypoint)
            if local_waypoint is not None
            else None
        )
        remote_record = (
            _canonical_waypoint_fields(remote_waypoint)
            if remote_waypoint is not None
            else None
        )

        if local_record is None and remote_record is None:
            continue
        if local_record is None:
            if remote_record == base_record:
                continue
            if remote_waypoint is None:
                continue
            result_by_key[key] = replace(remote_waypoint, datum=datum)
            continue
        if remote_record is None:
            if local_record == base_record:
                continue
            if local_waypoint is None:
                continue
            result_by_key[key] = local_waypoint
            continue

        if local_record == remote_record:
            if local_waypoint is None:
                continue
            result_by_key[key] = local_waypoint
        elif local_record == base_record:
            if remote_waypoint is None:
                continue
            result_by_key[key] = replace(remote_waypoint, datum=datum)
        elif remote_record == base_record:
            if local_waypoint is None:
                continue
            result_by_key[key] = local_waypoint
        else:
            merged_record = _merge_waypoint_records(
                base_record,
                local_record,
                remote_record,
            )
            result_by_key[key] = waypoint_from_fields(merged_record, datum)

    result: List[Waypoint] = []
    seen: set[tuple[str, str, str, int]] = set()
    for key in local_index:
        if key in result_by_key and key not in seen:
            result.append(result_by_key[key])
            seen.add(key)
    for key in remote_index:
        if key in result_by_key and key not in seen:
            result.append(result_by_key[key])
            seen.add(key)
    return result


def build_wpt_content(waypoints: Sequence[Waypoint], datum: str) -> str:
    """
    Возвращает содержимое файла .wpt (Waypoint File Version 1.1).

    Используется 24 поля записи в соответствии со спецификацией OziExplorer.
    """
    datum_text = sanitize_wpt_text(datum) or DEFAULT_DATUM
    lines: List[str] = [
        WPT_FILE_HEADER,
        datum_text,
        "Reserved 2",
        "Reserved 3",
    ]

    for index, waypoint in enumerate(waypoints, start=1):
        lines.append(",".join(_waypoint_record_fields(waypoint, index)))

    return "\r\n".join(lines) + "\r\n"


def write_wpt_file(
    path: os.PathLike[str] | str,
    waypoints: Sequence[Waypoint],
    datum: str,
    encoding: str,
) -> None:
    """Записывает .wpt в выбранной кодировке, сохраняя CRLF."""
    content = build_wpt_content(waypoints, datum)
    target = Path(path)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(
            file_descriptor,
            "w",
            encoding=encoding,
            errors="replace",
            newline="",
        ) as file:
            file.write(content)
        for attempt in range(5):
            try:
                os.replace(temporary_name, target)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _encoding_text_score(text: str) -> int:
    """Оценка «читаемости» текста для выбора кодировки .wpt."""
    common_cyrillic = 0
    rare_cyrillic = 0
    latin = 0
    box_drawing = 0
    control = 0
    mixed_words = 0
    word: List[str] = []

    def finish_word() -> None:
        nonlocal mixed_words
        if not word:
            return
        has_cyrillic = any("\u0400" <= char <= "\u04ff" for char in word)
        has_latin = any(
            ("A" <= char <= "Z")
            or ("a" <= char <= "z")
            or ("\u00c0" <= char <= "\u024f")
            for char in word
        )
        if has_cyrillic and has_latin:
            mixed_words += 1
        word.clear()

    for char in text:
        if char.isalpha():
            word.append(char)
        else:
            finish_word()

        if char in CYRILLIC_COMMON:
            common_cyrillic += 1
        elif "\u0400" <= char <= "\u04ff":
            rare_cyrillic += 1

        if (
            ("A" <= char <= "Z")
            or ("a" <= char <= "z")
            or ("\u00c0" <= char <= "\u024f")
        ):
            latin += 1
        if "\u2500" <= char <= "\u259f":
            box_drawing += 1
        if ord(char) < 32 and char not in "\r\n\t":
            control += 1

    finish_word()
    return (
        common_cyrillic * 4
        + latin * 2
        - mixed_words * 18
        - rare_cyrillic * 3
        - box_drawing * 2
        - control * 5
    )


def detect_wpt_encoding(data: bytes) -> str:
    """Подбирает кодировку существующего .wpt по содержимому."""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8"

    priorities = {"cp1251": 3, "utf-8": 2, "cp866": 1, "latin1": 0}
    best_encoding = DEFAULT_ENCODING
    best_key: Optional[tuple[int, int]] = None

    for encoding in ("cp1251", "utf-8", "cp866", "latin1"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        key = (_encoding_text_score(text), priorities[encoding])
        if best_key is None or key > best_key:
            best_key = key
            best_encoding = encoding
    return best_encoding


def read_wpt_file(path: os.PathLike[str] | str) -> tuple[str, List[Waypoint], str]:
    """Читает .wpt: возвращает датум, список точек и кодировку файла."""
    data = Path(path).read_bytes()
    encoding = detect_wpt_encoding(data)
    decode_encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else encoding
    text = data.decode(decode_encoding, errors="replace")
    lines = text.splitlines()

    if not lines or not lines[0].lstrip("\ufeff").strip():
        raise ValueError("Файл пуст и не является файлом путевых точек.")
    if (
        not lines[0]
        .lstrip("\ufeff")
        .strip()
        .lower()
        .startswith("oziexplorer waypoint file")
    ):
        raise ValueError("Файл не является файлом путевых точек OziExplorer (.wpt).")

    datum = lines[1].strip() if len(lines) > 1 and lines[1].strip() else DEFAULT_DATUM
    waypoints: List[Waypoint] = []

    for line_number, raw_line in enumerate(lines[4:], start=5):
        if not raw_line.strip():
            continue

        fields = raw_line.split(",")
        if len(fields) < 4:
            raise ValueError(
                f"Строка {line_number}: недостаточно полей в записи точки."
            )
        if len(fields) < len(DEFAULT_WAYPOINT_FIELDS):
            fields.extend(DEFAULT_WAYPOINT_FIELDS[len(fields) :])

        try:
            latitude = float(fields[2].strip())
            longitude = float(fields[3].strip())
        except ValueError as exc:
            raise ValueError(
                f"Строка {line_number}: некорректные координаты точки."
            ) from exc

        name = fields[1].strip()
        description = fields[10].strip() if len(fields) > 10 else ""
        color = ozi_color_to_hex(fields[9]) if len(fields) > 9 else DEFAULT_POINT_COLOR

        waypoints.append(
            Waypoint(
                name=name,
                latitude=latitude,
                longitude=longitude,
                datum=datum,
                description=description,
                color=color,
                raw_fields=tuple(fields),
            )
        )

    return datum, waypoints, encoding


def is_ozi_explorer_running() -> bool:
    """Проверяет, запущен ли процесс OziExplorer."""
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    tasklist = system_root / "System32" / "tasklist.exe"
    if not tasklist.is_file():
        return False

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [str(tasklist), "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=5,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return b"oziexp" in completed.stdout.lower()


# ---------------------------------------------------------------------------
# Добавление точек в OziExplorer через OziAPI.dll
# ---------------------------------------------------------------------------


OZI_API_CSHARP_TEMPLATE = r"""
using System;
using System.Runtime.InteropServices;

public static class OziApiBridge
{
    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziFindOzi", CallingConvention = CallingConvention.StdCall)]
    public static extern int oziFindOzi();

    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziAPIsetTimeout", CallingConvention = CallingConvention.StdCall)]
    public static extern int oziAPIsetTimeout(int timeout);

    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziConvertDatum", CallingConvention = CallingConvention.StdCall, CharSet = CharSet.Ansi, ExactSpelling = true)]
    public static extern int oziConvertDatum(ref string DatumFrom, ref string DatumTo, ref double lat, ref double lon);

    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziGetWpNumberFromName", CallingConvention = CallingConvention.StdCall, CharSet = CharSet.Ansi, ExactSpelling = true)]
    public static extern int oziGetWpNumberFromName(ref string name);

    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziCreateWP", CallingConvention = CallingConvention.StdCall, CharSet = CharSet.Ansi, ExactSpelling = true)]
    public static extern int oziCreateWP(ref string Name, int Symbol, double lat, double lon, double Altitude, double wpDate, int MapDisplayFormat, int PointerDirection, int GarminDisplayFormat, int ForeColor, int BackColor, int ProximityDistance, ref string Description, int FontSize, int FontStyle, int SymbolSize);

    [DllImport(@"__OZI_API_DLL__", EntryPoint = "oziCloseApi", CallingConvention = CallingConvention.StdCall)]
    public static extern int oziCloseApi();
}
"""


OZI_API_PS_TEMPLATE = r"""param([Parameter(Mandatory=$true)][string]$RequestFile)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$code = @'
__OZI_API_CSHARP__
'@

$loaded = $false
$response = $null
try {
    $request = Get-Content -LiteralPath $RequestFile -Raw -Encoding UTF8 | ConvertFrom-Json
    Add-Type -TypeDefinition $code
    $loaded = $true
    [void][OziApiBridge]::oziAPIsetTimeout(__OZI_API_TIMEOUT__)

    if ([OziApiBridge]::oziFindOzi() -ne 0) {
        $response = @{ ok = $false; error_code = 'ozi_not_running'; results = @() }
    }
    else {
        $results = @()
        $index = 0
        $knownSent = @($request.known_sent_names)
        foreach ($item in @($request.items)) {
            $index++
            $name = [string]$item.name
            $description = [string]$item.description
            $datum = [string]$item.datum
            $lat = [double]$item.lat
            $lon = [double]$item.lon
            $foreColor = [int]$item.fore_color
            $backColor = [int]$item.back_color

            $lookupName = $name
            $existing = [OziApiBridge]::oziGetWpNumberFromName([ref]$lookupName)
            if ($existing -gt 0) {
                if ($knownSent -contains $name) {
                    $results += @{ index = $index; name = $name; status = 'exists'; number = $existing }
                    continue
                }
            }
            elseif ($existing -lt 0) {
                $results += @{ index = $index; name = $name; status = 'error'; error_code = 'api_timeout' }
                continue
            }

            $sendLat = $lat
            $sendLon = $lon
            if ($datum -and ($datum -ne 'WGS 84')) {
                $datumFrom = $datum
                $datumTo = 'WGS 84'
                $converted = [OziApiBridge]::oziConvertDatum([ref]$datumFrom, [ref]$datumTo, [ref]$sendLat, [ref]$sendLon)
                if ($converted -lt 0) {
                    $results += @{ index = $index; name = $name; status = 'error'; error_code = 'api_timeout' }
                    continue
                }
                if (([Math]::Abs($sendLat - $lat) -lt 1e-12) -and ([Math]::Abs($sendLon - $lon) -lt 1e-12)) {
                    $results += @{ index = $index; name = $name; status = 'error'; error_code = 'datum_not_supported'; datum = $datum }
                    continue
                }
            }

            $createName = $name
            $createDescription = $description
            $number = [OziApiBridge]::oziCreateWP(
                [ref]$createName,
                1,
                [double]$sendLat,
                [double]$sendLon,
                [double]-777,
                [double]-1,
                3, 0, 0,
                $foreColor, $backColor, 0,
                [ref]$createDescription,
                6, 0, 17
            )

            if ($number -gt 0) {
                $results += @{ index = $index; name = $name; status = 'created'; number = $number; lat = $sendLat; lon = $sendLon }
            }
            elseif ($number -eq 0) {
                $results += @{ index = $index; name = $name; status = 'error'; error_code = 'create_failed' }
            }
            else {
                $results += @{ index = $index; name = $name; status = 'error'; error_code = 'api_timeout' }
            }
        }
        $response = @{ ok = $true; results = $results }
    }
}
catch {
    $response = @{ ok = $false; error_code = 'bridge_exception'; error = $_.Exception.Message; results = @() }
}
finally {
    if ($loaded) {
        try { [void][OziApiBridge]::oziCloseApi() } catch {}
    }
}

$response | ConvertTo-Json -Depth 6 -Compress
"""


def _csharp_verbatim_string(value: str) -> str:
    return value.replace('"', '""')


def find_ozi_api_dll(search_dirs: Sequence[Path] = ()) -> Optional[Path]:
    """Ищет OziAPI.dll рядом с приложением, OziExplorer или в типовых папках."""
    candidates: List[Path] = []

    environment_value = os.environ.get(OZI_API_ENV, "").strip().strip('"')
    if environment_value:
        environment_path = Path(
            os.path.expandvars(os.path.expanduser(environment_value))
        )
        candidates.append(environment_path)
        candidates.append(environment_path / OZI_API_DLL_NAME)

    candidates.append(Path(__file__).resolve().parent / OZI_API_DLL_NAME)
    candidates.extend(Path(directory) / OZI_API_DLL_NAME for directory in search_dirs)
    candidates.append(Path.cwd() / OZI_API_DLL_NAME)

    for base in (
        r"C:\OziExplorer",
        r"C:\Program Files\OziExplorer",
        r"C:\Program Files (x86)\OziExplorer",
    ):
        candidates.append(Path(base) / OZI_API_DLL_NAME)

    seen: set[str] = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve()).casefold()
        except OSError:
            key = str(candidate).casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def find_windows_powershell32() -> Optional[Path]:
    """
    32-битный Windows PowerShell.

    OziAPI.dll — 32-битная библиотека, поэтому из 64-битного Python её
    нельзя загрузить напрямую через ctypes. Для вызова используется
    встроенный 32-битный PowerShell (SysWOW64 на 64-битной Windows).
    """
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    for folder in ("SysWOW64", "System32"):
        candidate = (
            system_root / folder / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        )
        if candidate.is_file():
            return candidate
    return None


def _extract_api_payload(stdout: str) -> Optional[Dict[str, Any]]:
    text = stdout.strip().lstrip("\ufeff")
    if not text:
        return None

    candidates = [text]
    candidates.extend(
        line.strip() for line in reversed(text.splitlines()) if line.strip()
    )
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _run_ozi_api_bridge(
    dll_path: Path,
    request: Dict[str, Any],
    timeout: float,
) -> Dict[str, Any]:
    """Выполняет запрос к OziAPI через 32-битный Windows PowerShell."""
    powershell = find_windows_powershell32()
    if powershell is None:
        raise OziApiError(
            "Не найден 32-битный Windows PowerShell "
            "(SysWOW64\\WindowsPowerShell\\v1.0\\powershell.exe). "
            "Без него 64-битный Python не может вызвать 32-битную OziAPI.dll."
        )

    csharp_code = OZI_API_CSHARP_TEMPLATE.replace(
        "__OZI_API_DLL__",
        _csharp_verbatim_string(str(dll_path)),
    )
    powershell_script = OZI_API_PS_TEMPLATE.replace(
        "__OZI_API_CSHARP__",
        csharp_code,
    ).replace("__OZI_API_TIMEOUT__", str(OZI_API_TIMEOUT_MS))

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        with tempfile.TemporaryDirectory(prefix="ozi_api_") as temporary_directory:
            temp_dir = Path(temporary_directory)
            request_path = temp_dir / "request.json"
            script_path = temp_dir / "ozi_api_bridge.ps1"

            request_path.write_text(
                json.dumps(request, ensure_ascii=False),
                encoding="utf-8",
            )
            script_path.write_text(powershell_script, encoding="utf-8-sig")

            completed = subprocess.run(
                [
                    str(powershell),
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    str(request_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8-sig",
                errors="replace",
                timeout=timeout,
                creationflags=creationflags,
            )
    except subprocess.TimeoutExpired as exc:
        raise OziApiError("OziAPI не ответил за отведённое время.") from exc
    except OSError as exc:
        raise OziApiError(
            f"Не удалось подготовить или запустить 32-битный PowerShell:\n{exc}"
        ) from exc

    payload = _extract_api_payload(completed.stdout)
    if payload is None:
        details = (completed.stderr or completed.stdout or "").strip()
        details = " ".join(details.split())
        if len(details) > 900:
            details = details[:900] + "…"
        raise OziApiError(
            "OziAPI bridge не вернул корректный ответ."
            + (f"\n\n{details}" if details else "")
        )

    if not isinstance(payload.get("results"), list):
        payload["results"] = []
    return payload


def send_waypoints_via_ozi_api(
    dll_path: Path,
    waypoints: Sequence[Waypoint],
    known_sent_names: Sequence[str] = (),
) -> Dict[str, Any]:
    """Добавляет точки в запущенный OziExplorer через OziAPI.dll."""
    if not waypoints:
        return {"ok": True, "results": []}

    items: List[Dict[str, Any]] = []
    for index, waypoint in enumerate(waypoints, start=1):
        items.append(
            {
                "index": index,
                "name": sanitize_wpt_text(waypoint.name) or f"WP_{index:03d}",
                "description": sanitize_wpt_text(waypoint.description),
                "lat": waypoint.latitude,
                "lon": waypoint.longitude,
                "datum": sanitize_wpt_text(waypoint.datum) or DEFAULT_DATUM,
                "fore_color": waypoint_foreground_color(waypoint),
                "back_color": hex_to_ozi_color(waypoint.color),
            }
        )

    request = {
        "items": items,
        "known_sent_names": [
            sanitize_wpt_text(name) for name in known_sent_names if name
        ],
    }
    return _run_ozi_api_bridge(
        dll_path,
        request,
        timeout=max(30, 20 + 8 * len(items)),
    )


# ---------------------------------------------------------------------------
# Крупный шаблон ввода одной координаты (широты или долготы)
# ---------------------------------------------------------------------------


class CoordinateInput(ttk.LabelFrame):
    """Крупный шаблон ввода координаты с независимым выбором формата."""

    def __init__(self, master: tk.Misc, kind: str, **kwargs: Any) -> None:
        if kind not in ("lat", "lon"):
            raise ValueError("kind must be 'lat' or 'lon'")

        is_latitude = kind == "lat"
        title = "Широта" if is_latitude else "Долгота"
        super().__init__(
            master,
            text=title,
            padding=(12, 6, 12, 8),
            style="Coord.TLabelframe",
            **kwargs,
        )

        self.kind = kind
        self.is_latitude = is_latitude
        self.title_text = title
        self.genitive = "широты" if is_latitude else "долготы"
        self.accusative = "широту" if is_latitude else "долготу"
        self.max_degrees = 90 if is_latitude else 180
        self.degree_width = 2 if is_latitude else 3
        self.hemisphere_values: tuple[str, ...] = (
            ("N", "S") if is_latitude else ("E", "W")
        )
        self.default_hemisphere = "N" if is_latitude else "E"
        self.on_finish: Optional[Callable[[], None]] = None
        self.on_layout_changed: Optional[Callable[[], None]] = None

        self.mode_var = tk.StringVar(value=FORMAT_DD)
        self.hemisphere_var = tk.StringVar(value=self.default_hemisphere)
        self._mode = "DD"
        self._building = False

        self._fields: Dict[str, tk.StringVar] = {}
        self._entries: Dict[str, ttk.Entry] = {}
        self._limits: Dict[str, int] = {}
        self._order: List[str] = []

        self._vcmd = self.register(self._validate_field)

        self.columnconfigure(0, weight=1)

        format_row = ttk.Frame(self)
        format_row.grid(row=0, column=0, sticky="w", pady=(0, 4))
        ttk.Label(format_row, text="Формат ввода:").pack(side="left", padx=(0, 8))
        self.format_combo = ttk.Combobox(
            format_row,
            textvariable=self.mode_var,
            values=FORMAT_LABELS,
            state="readonly",
            width=19,
        )
        self.format_combo.pack(side="left")
        self.format_combo.bind("<<ComboboxSelected>>", self._on_format_selected)

        self.template_frame = ttk.Frame(self)
        self.template_frame.grid(row=1, column=0, sticky="w")

        self.feedback_label = ttk.Label(
            self,
            text="",
            style="Hint.TLabel",
            anchor="w",
        )
        self.feedback_label.grid(row=2, column=0, sticky="ew", pady=(4, 0))

        self._build_template()
        self.hemisphere_var.trace_add("write", self._on_hemisphere_changed)

    # ------------------------------------------------------------------
    # Построение и перестроение шаблона
    # ------------------------------------------------------------------

    def _on_format_selected(self, _event: Optional[tk.Event] = None) -> None:
        # При смене формата числовые поля очищаются, полушарие сохраняется.
        self._build_template()
        if self.on_layout_changed is not None:
            self.on_layout_changed()

    def _on_hemisphere_changed(self, *_args: Any) -> None:
        if not self._building:
            self._update_preview()

    def _build_template(self) -> None:
        self._building = True
        try:
            for child in self.template_frame.winfo_children():
                child.destroy()

            self._fields.clear()
            self._entries.clear()
            self._limits.clear()
            self._order.clear()

            self._mode = FORMAT_TO_MODE.get(self.mode_var.get(), "DD")

            self.hemisphere_combo = ttk.Combobox(
                self.template_frame,
                textvariable=self.hemisphere_var,
                values=self.hemisphere_values,
                state="readonly",
                width=2,
                justify="center",
                font=(MONO_FONT_FAMILY, HEMI_FONT_SIZE),
            )
            self.hemisphere_combo.pack(side="left", padx=(0, 8))

            if self._mode == "DD":
                # [N/S] [__] . [______] °
                self._add_input("deg", self.degree_width)
                self._add_separator(".")
                self._add_input("frac", 6)
                self._add_separator("°")
            elif self._mode == "DDM":
                # [N/S] [__] ° [__] . [____] '
                self._add_input("deg", self.degree_width)
                self._add_separator("°")
                self._add_input("min", 2)
                self._add_separator(".")
                self._add_input("min_frac", 4)
                self._add_separator("'")
            else:
                # [N/S] [__] ° [__] ' [__] . [___] "
                self._add_input("deg", self.degree_width)
                self._add_separator("°")
                self._add_input("min", 2)
                self._add_separator("'")
                self._add_input("sec", 2)
                self._add_separator(".")
                self._add_input("sec_frac", 3)
                self._add_separator('"')
        finally:
            self._building = False

        self._update_preview()

    def _add_input(self, role: str, limit: int) -> None:
        variable = tk.StringVar(master=self)
        variable.trace_add(
            "write",
            lambda *_args, current_role=role: self._on_field_changed(current_role),
        )

        entry = ttk.Entry(
            self.template_frame,
            textvariable=variable,
            width=limit,
            justify="center",
            font=BIG_FONT,
            takefocus=True,
        )
        entry.configure(
            validate="key",
            validatecommand=(self._vcmd, "%P", role),
        )
        entry.pack(side="left", padx=(0, 2))

        self._fields[role] = variable
        self._entries[role] = entry
        self._limits[role] = limit
        self._order.append(role)

    def _add_separator(self, text: str) -> None:
        ttk.Label(
            self.template_frame,
            text=text,
            font=BIG_FONT,
            takefocus=False,
        ).pack(side="left", padx=(0, 3))

    # ------------------------------------------------------------------
    # Валидация и автопереход
    # ------------------------------------------------------------------

    def _validate_field(self, proposed: str, role: str) -> bool:
        """Валидация ввода: только ASCII-цифры, допустимая длина и диапазон."""
        limit = self._limits.get(role)
        if limit is None:
            return False
        if len(proposed) > limit:
            return False
        if not all("0" <= char <= "9" for char in proposed):
            return False

        # Полностью введённые градусы не могут превышать максимум.
        if role == "deg" and len(proposed) == limit and proposed:
            if int(proposed) > self.max_degrees:
                return False

        # Полностью введённые минуты и секунды должны быть меньше 60.
        if role in ("min", "sec") and len(proposed) == limit and proposed:
            if int(proposed) >= 60:
                return False

        return True

    def _on_field_changed(self, role: str) -> None:
        if self._building:
            return

        self._update_preview()

        variable = self._fields.get(role)
        entry = self._entries.get(role)
        limit = self._limits.get(role, 0)
        if variable is None or entry is None or limit <= 0:
            return

        # Автопереход только при реальном вводе в активное поле.
        if self._field_is_complete(role, variable.get()) and self.focus_get() is entry:
            self._advance_from(role)

    def _field_is_complete(self, role: str, value: str) -> bool:
        """Определяет, когда ячейка заполнена и нужен автопереход."""
        limit = self._limits.get(role, 0)
        if limit <= 0:
            return False
        if len(value) >= limit:
            return True

        # В поле градусов долготы отводится три разряда, но значения
        # 19…99 уже не могут быть началом допустимой трёхзначной долготы
        # (190…999 больше 180). Поэтому после двух таких цифр переходим
        # к следующей ячейке, не заставляя вводить ведущий ноль.
        if self.kind == "lon" and role == "deg" and len(value) == 2:
            try:
                return int(value) >= 19
            except ValueError:
                return False
        return False

    def _advance_from(self, role: str) -> None:
        try:
            position = self._order.index(role)
        except ValueError:
            return

        next_position = position + 1
        if next_position < len(self._order):
            self._focus_role(self._order[next_position])
        elif self.on_finish is not None:
            self.on_finish()

    def _focus_role(self, role: str) -> None:
        entry = self._entries.get(role)
        if entry is None:
            return
        entry.focus_set()
        entry.icursor(tk.END)
        entry.selection_range(0, tk.END)

    def focus_first(self) -> None:
        if self._order:
            self._focus_role(self._order[0])

    def focus_format(self) -> None:
        self.format_combo.focus_set()

    def set_mode(self, mode_label: str) -> None:
        """Программно переключает формат ввода."""
        if mode_label not in FORMAT_LABELS:
            mode_label = FORMAT_DD
        if self.mode_var.get() == mode_label:
            return
        self.mode_var.set(mode_label)
        self._build_template()
        if self.on_layout_changed is not None:
            self.on_layout_changed()

    def set_dd_value(self, value: float) -> None:
        """Заполняет шаблон значением в десятичных градусах (режим DD)."""
        if self._mode != "DD":
            raise ValueError("CoordinateInput must be in DD mode")

        number = round(float(value) * 1_000_000)
        negative = number < 0
        degrees, fraction = divmod(abs(number), 1_000_000)
        if self.is_latitude:
            hemisphere = "S" if negative else "N"
        else:
            hemisphere = "W" if negative else "E"

        self._building = True
        try:
            self.hemisphere_var.set(hemisphere)
            self._fields["deg"].set(f"{degrees:0{self.degree_width}d}")
            self._fields["frac"].set(f"{fraction:06d}")
        finally:
            self._building = False
        self._update_preview()

    # ------------------------------------------------------------------
    # Расчёт значения
    # ------------------------------------------------------------------

    def is_blank(self) -> bool:
        """True, если ни одно числовое поле шаблона не заполнено."""
        return not any(variable.get().strip() for variable in self._fields.values())

    def clear(self, keep_hemisphere: bool = True) -> None:
        """Очищает числовые поля, сохраняя формат и (по умолчанию) полушарие."""
        self._building = True
        try:
            for variable in self._fields.values():
                variable.set("")
            if not keep_hemisphere:
                self.hemisphere_var.set(self.default_hemisphere)
        finally:
            self._building = False
        self._update_preview()

    def _int_value(self, role: str) -> int:
        text = self._fields[role].get().strip()
        if not text:
            return 0
        try:
            return int(text)
        except ValueError as exc:
            raise CoordinateError("Допускаются только цифры.") from exc

    def _fraction_value(self, role: str) -> float:
        """
        Значение дробной ячейки.

        Незаполненные разряды справа считаются нулями: «5» в ячейке
        дробной части означает 0.5, а «05» — 0.05.
        """
        text = self._fields[role].get().strip()
        if not text:
            return 0.0
        try:
            return int(text) / (10 ** len(text))
        except ValueError as exc:
            raise CoordinateError("Допускаются только цифры.") from exc

    def _range_message(self) -> str:
        if self.is_latitude:
            return "Широта должна быть в диапазоне от 0° до 90°."
        return "Долгота должна быть в диапазоне от 0° до 180°."

    def get_decimal_degrees(self) -> float:
        """Возвращает координату в десятичных градусах или выбрасывает ошибку."""
        degree_text = self._fields["deg"].get().strip()
        if not degree_text:
            raise CoordinateError(f"Введите градусы {self.genitive}.")

        degrees = self._int_value("deg")
        if degrees > self.max_degrees:
            raise CoordinateError(self._range_message())

        if self._mode == "DD":
            fraction = self._fraction_value("frac")
            if degrees == self.max_degrees and fraction > 0:
                raise CoordinateError(self._range_message())
            value = degrees + fraction

        elif self._mode == "DDM":
            minutes = self._int_value("min")
            if minutes >= 60:
                raise CoordinateError(f"Минуты {self.genitive} должны быть меньше 60.")
            minute_fraction = self._fraction_value("min_frac")
            total_minutes = minutes + minute_fraction
            if degrees == self.max_degrees and total_minutes > 0:
                raise CoordinateError(self._range_message())
            value = degrees + total_minutes / 60.0

        else:  # DMS
            minutes = self._int_value("min")
            if minutes >= 60:
                raise CoordinateError(f"Минуты {self.genitive} должны быть меньше 60.")

            seconds = self._int_value("sec")
            if seconds >= 60:
                raise CoordinateError(f"Секунды {self.genitive} должны быть меньше 60.")

            second_fraction = self._fraction_value("sec_frac")
            total_seconds = seconds + second_fraction
            if degrees == self.max_degrees and (minutes > 0 or total_seconds > 0):
                raise CoordinateError(self._range_message())

            value = degrees + minutes / 60.0 + total_seconds / 3600.0

        hemisphere = self.hemisphere_var.get().strip().upper()
        if hemisphere in ("S", "W"):
            value = -value

        if abs(value) < 1e-15:
            value = 0.0
        return value

    def _update_preview(self) -> None:
        if self.is_blank():
            self.feedback_label.configure(text=EMPTY_FRACTION_HINT, style="Hint.TLabel")
            return
        try:
            value = self.get_decimal_degrees()
        except CoordinateError as exc:
            self.feedback_label.configure(text=str(exc), style="Error.TLabel")
        else:
            self.feedback_label.configure(
                text=f"= {format_coordinate_dd(value)}°",
                style="Ok.TLabel",
            )


# ---------------------------------------------------------------------------
# Основное окно приложения
# ---------------------------------------------------------------------------


class OziWaypointApp:
    """Графический интерфейс приложения."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(app_window_title())
        self._configure_window()
        self._configure_styles()
        self._load_config()

        self.datum_var = tk.StringVar(value=DEFAULT_DATUM)
        self.encoding_var = tk.StringVar(value=DEFAULT_ENCODING)
        self.name_var = tk.StringVar()
        self.description_var = tk.StringVar()
        self.point_color_var = tk.StringVar(
            value=point_color_label(self._default_color_hex)
        )
        self._form_color_hex = self._default_color_hex

        self.waypoints: Dict[str, Waypoint] = {}
        self._next_row_id = 1
        self._current_file: Optional[Path] = None
        self._file_baseline: List[Waypoint] = []
        self._editing_item_id: Optional[str] = None
        self._file_datum = DEFAULT_DATUM
        self._api_busy = False
        self._api_queue = queue.Queue()
        self._api_sent_names: set[str] = set()
        self._tree_tags: set[str] = set()
        self._last_save_merged_external = False

        self._build_ui()
        self._bind_shortcuts()

        # Автопереход внутри шаблона; после последнего поля широты
        # Tab переходит на выбор формата долготы, а после последнего
        # поля долготы фокус идёт на кнопку добавления точки.
        self.lat_input.on_finish = None
        self.lon_input.on_finish = self.add_button.focus_set
        self.lat_input.on_layout_changed = self._update_minimum_width
        self.lon_input.on_layout_changed = self._update_minimum_width

        self._update_minimum_width()
        self._update_count()
        self._set_color(self._default_color_hex, remember=False)
        self._refresh_action_buttons()
        self._update_ozi_path_label()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._startup_select_file)

    # ------------------------------------------------------------------
    # Оформление и геометрия
    # ------------------------------------------------------------------

    def _configure_window(self) -> None:
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()

        width = max(1000, min(1220, screen_width - 80))
        height = max(680, min(880, screen_height - 80))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 3)

        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(1000, 680)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)

        style.configure("TLabel", font=("Segoe UI", 10))
        style.configure("TButton", font=("Segoe UI", 10))
        style.configure("TLabelframe.Label", font=("Segoe UI Semibold", 10))
        style.configure("Coord.TLabelframe.Label", font=("Segoe UI Semibold", 11))

        style.configure("Hint.TLabel", font=("Segoe UI", 9), foreground="#6b7280")
        style.configure("Ok.TLabel", font=("Segoe UI", 9), foreground="#15803d")
        style.configure("Error.TLabel", font=("Segoe UI", 9), foreground="#b91c1c")

        style.configure(
            "Primary.TButton",
            font=("Segoe UI Semibold", 11),
            padding=(18, 8),
        )
        style.configure("Treeview", font=("Segoe UI", 10), rowheight=26)
        style.configure("Treeview.Heading", font=("Segoe UI Semibold", 10))

        # Шрифт списков выпадающих меню задаём корректным Tk-дескриптором:
        # имя семейства с пробелом должно быть в фигурных скобках.
        self.root.option_add("*TCombobox*Listbox.font", "{Segoe UI} 10")

    # ------------------------------------------------------------------
    # Расположение OziExplorer (используется для поиска OziAPI.dll)
    # ------------------------------------------------------------------

    def _load_config(self) -> None:
        self._config: Dict[str, Any] = {}
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as file:
                data = json.load(file)
            if isinstance(data, dict):
                self._config = data
        except (OSError, ValueError):
            self._config = {}

        configured = self._config.get("ozi_exe", "")
        self._configured_ozi_exe = (
            str(configured).strip().strip('"') if configured else ""
        )
        configured_color = normalize_hex_color(
            self._config.get("point_color", DEFAULT_POINT_COLOR)
        )
        self._default_color_hex = (
            configured_color
            if configured_color in POINT_COLOR_LABELS
            else DEFAULT_POINT_COLOR
        )

    def _save_config(self) -> None:
        self._config["ozi_exe"] = self._configured_ozi_exe
        self._config["point_color"] = self._default_color_hex
        try:
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as file:
                json.dump(self._config, file, ensure_ascii=False, indent=2)
        except OSError as exc:
            messagebox.showwarning(
                "Настройки",
                f"Не удалось сохранить настройки:\n{exc}",
                parent=self.root,
            )

    def _effective_ozi_exe(self) -> Optional[Path]:
        """Ищет существующий OziExp.exe: настройка, переменная среды, типовые пути."""
        raw_candidates: List[str] = [
            self._configured_ozi_exe,
            os.environ.get(OZI_EXE_ENV, ""),
        ]
        raw_candidates.extend(OZI_EXE_CANDIDATES)

        for raw in raw_candidates:
            raw = raw.strip().strip('"')
            if not raw:
                continue
            expanded = os.path.expandvars(os.path.expanduser(raw))
            candidate = Path(expanded)
            if candidate.is_file():
                return candidate
        return None

    def _choose_ozi_exe(self) -> None:
        effective = self._effective_ozi_exe()
        if effective is not None:
            initial_directory = effective.parent
        elif self._configured_ozi_exe:
            initial_directory = Path(self._configured_ozi_exe).parent
        else:
            initial_directory = Path.home()

        selected = filedialog.askopenfilename(
            parent=self.root,
            title="Выберите OziExp.exe",
            initialdir=str(initial_directory),
            filetypes=[
                ("OziExplorer (OziExp.exe)", "OziExp.exe"),
                ("Исполняемые файлы", "*.exe"),
                ("Все файлы", "*.*"),
            ],
        )
        if not selected:
            return

        self._configured_ozi_exe = selected
        self._save_config()
        self._update_ozi_path_label()

    def _update_ozi_path_label(self) -> None:
        effective = self._effective_ozi_exe()
        if effective is not None:
            text = f"OziExp.exe: {effective}"
        elif self._configured_ozi_exe:
            text = (
                f"OziExp.exe не найден по пути: {self._configured_ozi_exe}. "
                "Файл будет открыт по ассоциации Windows."
            )
        else:
            text = "OziExp.exe не задан. Файл будет открыт по ассоциации Windows."
        self.ozi_path_label.configure(text=text)

    def _resize_ozi_path_label(self, event: tk.Event) -> None:
        self.ozi_path_label.configure(wraplength=max(240, event.width - 270))

    def _resize_file_path_label(self, event: tk.Event) -> None:
        self.file_path_label.configure(wraplength=max(240, event.width - 270))

    def _update_minimum_width(self) -> None:
        """Не даёт окну стать уже, чем требуется текущему шаблону."""
        self.root.update_idletasks()
        required_width = max(1000, self.root.winfo_reqwidth())
        self.root.minsize(required_width, 680)
        if 1 < self.root.winfo_width() < required_width:
            self.root.geometry(f"{required_width}x{self.root.winfo_height()}")

    # ------------------------------------------------------------------
    # Построение интерфейса
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=(14, 10, 14, 12))
        main.grid(row=0, column=0, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        self._build_settings(main)
        self._build_attributes(main)
        self._build_coordinates(main)
        self._build_table(main)
        self._build_bottom_buttons(main)

    def _build_settings(self, parent: ttk.Frame) -> None:
        settings = ttk.LabelFrame(parent, text="Параметры файла", padding=(12, 8))
        settings.grid(row=0, column=0, sticky="ew")
        settings.columnconfigure(4, weight=1)

        ttk.Label(settings, text="Датум / система координат:").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.datum_combo = ttk.Combobox(
            settings,
            textvariable=self.datum_var,
            values=DATUMS,
            state="normal",
            width=27,
        )
        self.datum_combo.grid(row=0, column=1, sticky="w", padx=(0, 18))

        ttk.Label(settings, text="Кодировка .wpt:").grid(
            row=0, column=2, sticky="w", padx=(0, 6)
        )
        self.encoding_combo = ttk.Combobox(
            settings,
            textvariable=self.encoding_var,
            values=ENCODINGS,
            state="readonly",
            width=10,
        )
        self.encoding_combo.grid(row=0, column=3, sticky="w")
        self.datum_combo.bind("<<ComboboxSelected>>", self._on_datum_changed)
        self.datum_combo.bind("<FocusOut>", self._on_datum_changed)
        self.datum_combo.bind("<Return>", self._on_datum_changed)
        self.encoding_combo.bind("<<ComboboxSelected>>", self._on_encoding_changed)

        file_row = ttk.Frame(settings)
        file_row.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(6, 0))
        file_row.columnconfigure(1, weight=1)

        ttk.Label(file_row, text="Файл точек:").grid(row=0, column=0, sticky="w")
        self.file_path_var = tk.StringVar(value="не выбран")
        self.file_path_label = ttk.Label(
            file_row,
            textvariable=self.file_path_var,
            style="Hint.TLabel",
            anchor="w",
            justify="left",
            wraplength=650,
        )
        self.file_path_label.grid(row=0, column=1, sticky="ew", padx=(6, 12))

        self.open_file_button = ttk.Button(
            file_row,
            text="Открыть…",
            command=self._open_file_dialog,
        )
        self.open_file_button.grid(row=0, column=2, sticky="e")

        self.create_file_button = ttk.Button(
            file_row,
            text="Создать…",
            command=self._create_file_dialog,
        )
        self.create_file_button.grid(row=0, column=3, sticky="e", padx=(6, 0))

        file_row.bind("<Configure>", self._resize_file_path_label, add="+")

        ozi_row = ttk.Frame(settings)
        ozi_row.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(6, 0))
        ozi_row.columnconfigure(1, weight=1)

        ttk.Label(ozi_row, text="OziExplorer:").grid(row=0, column=0, sticky="w")
        self.ozi_path_label = ttk.Label(
            ozi_row,
            text="",
            style="Hint.TLabel",
            anchor="w",
            justify="left",
            wraplength=650,
        )
        self.ozi_path_label.grid(row=0, column=1, sticky="ew", padx=(6, 12))

        self.ozi_path_button = ttk.Button(
            ozi_row,
            text="Путь к OziExp.exe…",
            command=self._choose_ozi_exe,
        )
        self.ozi_path_button.grid(row=0, column=2, sticky="e")

        ozi_row.bind("<Configure>", self._resize_ozi_path_label, add="+")

    def _build_attributes(self, parent: ttk.Frame) -> None:
        attributes = ttk.LabelFrame(parent, text="Атрибуты точки", padding=(12, 8))
        attributes.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        attributes.columnconfigure(1, weight=1)
        attributes.columnconfigure(3, weight=2)

        ttk.Label(attributes, text="Название:").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.name_entry = ttk.Entry(
            attributes,
            textvariable=self.name_var,
            width=24,
        )
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=(0, 18))

        ttk.Label(attributes, text="Описание:").grid(
            row=0, column=2, sticky="w", padx=(0, 6)
        )
        self.description_entry = ttk.Entry(
            attributes,
            textvariable=self.description_var,
        )
        self.description_entry.grid(row=0, column=3, sticky="ew")

        ttk.Label(attributes, text="Цвет плашки:").grid(
            row=0, column=4, sticky="w", padx=(18, 4)
        )
        self.color_combo = ttk.Combobox(
            attributes,
            textvariable=self.point_color_var,
            values=[label for label, _color in POINT_COLOR_CHOICES],
            state="readonly",
            width=14,
        )
        self.color_combo.grid(row=0, column=5, sticky="w")
        self.color_combo.bind(
            "<<ComboboxSelected>>",
            self._on_color_selected,
        )

        self.color_swatch = tk.Canvas(
            attributes,
            width=20,
            height=20,
            highlightthickness=1,
            highlightbackground="#9ca3af",
            bg=DEFAULT_POINT_COLOR,
        )
        self.color_swatch.grid(row=0, column=6, sticky="w", padx=(6, 0))

        self.color_hex_label = ttk.Label(
            attributes,
            text=DEFAULT_POINT_COLOR,
            style="Hint.TLabel",
        )
        self.color_hex_label.grid(row=0, column=7, sticky="w", padx=(4, 0))

        ttk.Label(
            attributes,
            text=(
                "Если название пустое — WP_001, WP_002 и т. д. "
                "Запятые в названии и описании при экспорте заменяются на «;»."
            ),
            style="Hint.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=1, column=0, columnspan=8, sticky="w", pady=(5, 0))

    def _build_coordinates(self, parent: ttk.Frame) -> None:
        coordinates = ttk.Frame(parent)
        coordinates.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        coordinates.columnconfigure(0, weight=1, uniform="coord")
        coordinates.columnconfigure(1, weight=1, uniform="coord")

        self.lat_input = CoordinateInput(coordinates, "lat")
        self.lat_input.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self.lon_input = CoordinateInput(coordinates, "lon")
        self.lon_input.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

    def _build_table(self, parent: ttk.Frame) -> None:
        table_frame = ttk.LabelFrame(parent, text="Добавленные точки", padding=(12, 8))
        table_frame.grid(row=3, column=0, sticky="nsew", pady=(8, 0))
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(table_frame)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        self.add_button = ttk.Button(
            toolbar,
            text="Добавить точку в таблицу",
            command=self._on_add_clicked,
        )
        self.add_button.pack(side="left")

        self.delete_button = ttk.Button(
            toolbar,
            text="Удалить выбранную строку",
            command=self._delete_selected,
        )
        self.delete_button.pack(side="left", padx=(8, 0))

        self.cancel_edit_button = ttk.Button(
            toolbar,
            text="Отмена",
            command=self._cancel_edit,
            state="disabled",
        )
        self.cancel_edit_button.pack(side="left", padx=(8, 0))

        self.count_label = ttk.Label(toolbar, text="Точек: 0", style="Hint.TLabel")
        self.count_label.pack(side="right")

        columns = ("name", "lat", "lon", "datum", "color", "description")
        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=6,
        )

        self.tree.heading("name", text="Название", anchor="w")
        self.tree.heading("lat", text="Широта (DD)", anchor="center")
        self.tree.heading("lon", text="Долгота (DD)", anchor="center")
        self.tree.heading("datum", text="Датум", anchor="w")
        self.tree.heading("color", text="Плашка", anchor="center")
        self.tree.heading("description", text="Описание", anchor="w")

        self.tree.column("name", width=150, minwidth=100, anchor="w", stretch=False)
        self.tree.column("lat", width=125, minwidth=115, anchor="center", stretch=False)
        self.tree.column("lon", width=125, minwidth=115, anchor="center", stretch=False)
        self.tree.column("datum", width=190, minwidth=140, anchor="w", stretch=False)
        self.tree.column("color", width=80, minwidth=70, anchor="center", stretch=False)
        self.tree.column(
            "description", width=340, minwidth=160, anchor="w", stretch=True
        )

        self.tree.grid(row=1, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.tree.yview
        )
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.bind("<Delete>", self._on_tree_delete)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

    def _build_bottom_buttons(self, parent: ttk.Frame) -> None:
        bottom = ttk.Frame(parent)
        bottom.grid(row=4, column=0, sticky="ew", pady=(10, 0))

        self.save_button = ttk.Button(
            bottom,
            text="Сохранить",
            command=self._on_save_clicked,
            style="Primary.TButton",
        )
        self.save_button.pack(side="left")

        self.ozi_button = ttk.Button(
            bottom,
            text="Добавить / Загрузить в Ozi",
            command=self._add_or_load_ozi,
            style="Primary.TButton",
        )
        self.ozi_button.pack(side="left", padx=(10, 0))

    def _bind_shortcuts(self) -> None:
        # Enter на любой ttk-кнопке запускает её действие.
        self.root.bind_class("TButton", "<Return>", self._invoke_button_on_enter)
        self.root.bind_class("TButton", "<KP_Enter>", self._invoke_button_on_enter)

        self.root.bind("<Return>", self._on_entry_return)
        self.root.bind("<KP_Enter>", self._on_entry_return)
        self.root.bind("<Escape>", self._on_escape)
        self.root.bind("<Control-Return>", self._shortcut_add_point)
        self.root.bind("<Control-o>", self._shortcut_open)
        self.root.bind("<Control-O>", self._shortcut_open)
        self.root.bind("<Control-n>", self._shortcut_create)
        self.root.bind("<Control-N>", self._shortcut_create)
        self.root.bind("<Control-s>", self._shortcut_save)
        self.root.bind("<Control-S>", self._shortcut_save)

    def _invoke_button_on_enter(self, event: tk.Event) -> str:
        widget = event.widget
        try:
            if isinstance(widget, ttk.Button) and not widget.instate(["disabled"]):
                widget.invoke()
        except tk.TclError:
            pass
        return "break"

    def _on_entry_return(self, event: tk.Event) -> Optional[str]:
        coordinate_entries = {
            entry
            for panel in (self.lat_input, self.lon_input)
            for entry in panel._entries.values()
        }
        if event.widget in (self.name_entry, self.description_entry) or (
            event.widget in coordinate_entries
        ):
            self._on_add_clicked()
            return "break"
        return None

    def _on_escape(self, _event: tk.Event) -> Optional[str]:
        if self._editing_item_id is not None:
            self._cancel_edit()
            return "break"
        return None

    def _shortcut_add_point(self, _event: tk.Event) -> str:
        self._on_add_clicked()
        return "break"

    def _shortcut_open(self, _event: tk.Event) -> str:
        self._open_file_dialog()
        return "break"

    def _shortcut_create(self, _event: tk.Event) -> str:
        self._create_file_dialog()
        return "break"

    def _shortcut_save(self, _event: tk.Event) -> str:
        self._on_save_clicked()
        return "break"

    # ------------------------------------------------------------------
    # Файл точек
    # ------------------------------------------------------------------

    def _startup_select_file(self) -> None:
        while self._current_file is None:
            if not self.root.winfo_exists():
                return
            choice = self._ask_startup_choice()
            if choice is None or choice == "exit":
                if self.root.winfo_exists():
                    self.root.destroy()
                return
            if not self.root.winfo_exists():
                return

            if choice == "open":
                selected = filedialog.askopenfilename(
                    parent=self.root,
                    title="Открыть файл путевых точек",
                    defaultextension=".wpt",
                    filetypes=[
                        ("Файлы путевых точек OziExplorer", "*.wpt"),
                        ("Все файлы", "*.*"),
                    ],
                )
                if selected and self._open_file_path(Path(selected)):
                    break
            elif choice == "new":
                selected = filedialog.asksaveasfilename(
                    parent=self.root,
                    title="Создать файл путевых точек",
                    defaultextension=".wpt",
                    initialfile="waypoints.wpt",
                    filetypes=[
                        ("Файлы путевых точек OziExplorer", "*.wpt"),
                        ("Все файлы", "*.*"),
                    ],
                )
                if selected and self._create_file_path(Path(selected)):
                    break

        if self.root.winfo_exists():
            self.name_entry.focus_set()

    def _ask_startup_choice(self) -> Optional[str]:
        result: Dict[str, Optional[str]] = {"value": None}
        dialog = tk.Toplevel(self.root)
        dialog.title("Файл точек OziExplorer")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.protocol(
            "WM_DELETE_WINDOW",
            lambda: self._finish_startup_choice(dialog, result, None),
        )

        frame = ttk.Frame(dialog, padding=(24, 18))
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="Выберите файл путевых точек",
            font=("Segoe UI Semibold", 12),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text=(
                "Все точки будут храниться в выбранном файле .wpt.\n"
                "Можно открыть существующий файл или создать новый."
            ),
            style="Hint.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(6, 14))

        open_button = ttk.Button(
            frame,
            text="Открыть существующий…",
            command=lambda: self._finish_startup_choice(dialog, result, "open"),
        )
        open_button.pack(fill="x")
        ttk.Button(
            frame,
            text="Создать новый…",
            command=lambda: self._finish_startup_choice(dialog, result, "new"),
        ).pack(fill="x", pady=(8, 0))
        ttk.Button(
            frame,
            text="Выход",
            command=lambda: self._finish_startup_choice(dialog, result, "exit"),
        ).pack(fill="x", pady=(8, 0))

        dialog.update_idletasks()
        width = dialog.winfo_reqwidth()
        height = dialog.winfo_reqheight()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - width) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - height) // 3)
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        open_button.focus_set()
        dialog.wait_window()
        return result["value"]

    @staticmethod
    def _finish_startup_choice(
        dialog: tk.Toplevel,
        result: Dict[str, Optional[str]],
        value: Optional[str],
    ) -> None:
        result["value"] = value
        dialog.destroy()

    def _file_action_allowed(self) -> bool:
        if self._api_busy:
            messagebox.showinfo(
                "OziAPI",
                "Дождитесь завершения отправки в OziExplorer.",
                parent=self.root,
            )
            return False
        if self._editing_item_id is not None:
            messagebox.showinfo(
                "Редактирование",
                "Сначала сохраните изменения или нажмите «Отмена».",
                parent=self.root,
            )
            return False
        return True

    def _open_file_dialog(self) -> None:
        if not self._file_action_allowed():
            return
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="Открыть файл путевых точек",
            defaultextension=".wpt",
            filetypes=[
                ("Файлы путевых точек OziExplorer", "*.wpt"),
                ("Все файлы", "*.*"),
            ],
        )
        if selected and self._open_file_path(Path(selected)):
            self.name_entry.focus_set()

    def _create_file_dialog(self) -> None:
        if not self._file_action_allowed():
            return
        selected = filedialog.asksaveasfilename(
            parent=self.root,
            title="Создать файл путевых точек",
            defaultextension=".wpt",
            initialfile="waypoints.wpt",
            filetypes=[
                ("Файлы путевых точек OziExplorer", "*.wpt"),
                ("Все файлы", "*.*"),
            ],
        )
        if selected and self._create_file_path(Path(selected)):
            self.name_entry.focus_set()

    def _open_file_path(self, path: Path) -> bool:
        if not self._file_action_allowed():
            return False

        try:
            datum, waypoints, encoding = read_wpt_file(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Ошибка открытия файла",
                f"Не удалось открыть файл:\n{path}\n\n{exc}",
                parent=self.root,
            )
            return False

        self._current_file = path
        self._file_datum = datum
        self.datum_var.set(datum)
        self.encoding_var.set(encoding)
        self._api_sent_names.clear()
        self._set_model(waypoints)
        self._file_baseline = list(waypoints)
        self._last_save_merged_external = False
        self._editing_item_id = None
        self._clear_inputs_after_add()
        self._update_file_display()
        self._refresh_action_buttons()
        self.name_entry.focus_set()
        return True

    def _create_file_path(self, path: Path) -> bool:
        if not self._file_action_allowed():
            return False

        datum = self._get_datum(show_error=True)
        if datum is None:
            return False
        encoding = self._get_encoding()

        try:
            write_wpt_file(path, [], datum, encoding)
        except (OSError, LookupError, UnicodeError) as exc:
            messagebox.showerror(
                "Ошибка создания файла",
                f"Не удалось создать файл:\n{path}\n\n{exc}",
                parent=self.root,
            )
            return False

        self._current_file = path
        self._file_datum = datum
        self.encoding_var.set(encoding)
        self._api_sent_names.clear()
        self._set_model([])
        self._file_baseline = []
        self._last_save_merged_external = False
        self._editing_item_id = None
        self._clear_inputs_after_add()
        self._update_file_display()
        self._refresh_action_buttons()
        self.name_entry.focus_set()
        return True

    def _update_file_display(self) -> None:
        if self._current_file is None:
            self.file_path_var.set("не выбран")
            self.root.title(app_window_title())
            return
        self.file_path_var.set(str(self._current_file))
        self.root.title(app_window_title(self._current_file.name))

    def _apply_current_datum(self, show_error: bool = True) -> bool:
        datum = self._get_datum(show_error=show_error)
        if datum is None:
            return False

        self._file_datum = datum
        for item_id, waypoint in list(self.waypoints.items()):
            if waypoint.datum == datum:
                continue
            updated = replace(waypoint, datum=datum)
            self.waypoints[item_id] = updated
            self._update_tree_row(item_id, updated)
        return True

    def _on_datum_changed(self, _event: Optional[tk.Event] = None) -> None:
        if self._api_busy or self._editing_item_id is not None:
            return
        datum = self.datum_var.get().strip()
        if not datum:
            return

        changed = datum != self._file_datum or any(
            waypoint.datum != datum for waypoint in self.waypoints.values()
        )
        if not self._apply_current_datum(show_error=False):
            return
        if changed and self._current_file is not None:
            self._save_current_file()

    def _on_encoding_changed(self, _event: Optional[tk.Event] = None) -> None:
        if self._api_busy or self._editing_item_id is not None:
            return
        if self._current_file is not None:
            self._save_current_file()

    def _save_current_file(self, show_message: bool = False) -> bool:
        if self._current_file is None:
            return False
        if not self._apply_current_datum(show_error=True):
            return False

        try:
            _remote_datum, remote_points, _remote_encoding = read_wpt_file(
                self._current_file
            )
        except FileNotFoundError:
            remote_points = list(self._file_baseline)
        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Ошибка чтения файла",
                (
                    f"Не удалось прочитать файл перед сохранением:\n"
                    f"{self._current_file}\n\n{exc}"
                ),
                parent=self.root,
            )
            return False

        local_points = self._ordered_waypoints()
        remote_changed = waypoint_snapshot_signature(
            remote_points
        ) != waypoint_snapshot_signature(self._file_baseline)
        merged_points = merge_waypoint_lists(
            self._file_baseline,
            local_points,
            remote_points,
            self._file_datum,
        )

        try:
            write_wpt_file(
                self._current_file,
                merged_points,
                self._file_datum,
                self._get_encoding(),
            )
        except (OSError, LookupError, UnicodeError) as exc:
            messagebox.showerror(
                "Ошибка сохранения",
                f"Не удалось сохранить файл:\n{self._current_file}\n\n{exc}",
                parent=self.root,
            )
            return False

        self._file_baseline = list(merged_points)
        self._last_save_merged_external = remote_changed
        if remote_changed:
            self._api_sent_names.update(waypoint.name for waypoint in merged_points)
        if merged_points != local_points:
            self._set_model(merged_points)

        if show_message:
            self._show_saved_message()
        return True

    def _show_saved_message(self) -> None:
        if self._current_file is None:
            return
        message = (
            f"Файл:\n{self._current_file}\n\n"
            f"Точек: {len(self.waypoints)}\n"
            f"Датум: {self._file_datum}\n"
            f"Кодировка: {self._get_encoding()}"
        )
        if self._last_save_merged_external:
            message += "\n\nВнешние изменения файла объединены с таблицей."
        messagebox.showinfo(
            "Файл сохранён",
            message,
            parent=self.root,
        )

    def _on_save_clicked(self) -> None:
        if self._api_busy:
            messagebox.showinfo(
                "OziAPI",
                "Дождитесь завершения отправки в OziExplorer.",
                parent=self.root,
            )
            return
        if self._current_file is None:
            messagebox.showinfo(
                "Файл не выбран",
                "Сначала откройте или создайте файл точек.",
                parent=self.root,
            )
            return
        if self._editing_item_id is not None:
            if not self._update_point_internal():
                return
            self._show_saved_message()
            return
        if not (self.lat_input.is_blank() and self.lon_input.is_blank()):
            if not self._add_point_internal():
                return
            self._show_saved_message()
            return
        self._save_current_file(show_message=True)

    def _on_close(self) -> None:
        try:
            if self._current_file is not None:
                self._save_current_file(show_message=False)
        finally:
            self.root.destroy()

    def _refresh_action_buttons(self) -> None:
        editing = self._editing_item_id is not None
        busy = self._api_busy
        normal = not editing and not busy

        add_text = "Сохранить изменения" if editing else "Добавить точку в таблицу"
        self.add_button.configure(
            text=add_text,
            state="normal" if not busy else "disabled",
        )
        self.cancel_edit_button.configure(
            state="normal" if editing and not busy else "disabled"
        )
        self.ozi_button.configure(
            state="normal" if normal else "disabled",
            text="Отправка в Ozi…" if busy else "Добавить / Загрузить в Ozi",
        )
        self.save_button.configure(state="normal" if not busy else "disabled")
        self.delete_button.configure(state="normal" if normal else "disabled")
        self.open_file_button.configure(state="normal" if normal else "disabled")
        self.create_file_button.configure(state="normal" if normal else "disabled")
        self.color_combo.configure(state="readonly" if not busy else "disabled")
        self.datum_combo.configure(state="normal" if normal else "disabled")
        self.encoding_combo.configure(state="readonly" if normal else "disabled")

    # ------------------------------------------------------------------
    # Данные точки и таблица
    # ------------------------------------------------------------------

    def _get_datum(self, show_error: bool = True) -> Optional[str]:
        datum = self.datum_var.get().strip()
        if datum:
            return datum
        if show_error:
            messagebox.showerror(
                "Не указан датум",
                "Выберите датум из списка или введите его вручную.",
                parent=self.root,
            )
            self.datum_combo.focus_set()
        return None

    def _get_encoding(self) -> str:
        return self.encoding_var.get().strip() or DEFAULT_ENCODING

    def _next_auto_name(self) -> str:
        highest = 0
        for waypoint in self.waypoints.values():
            name = waypoint.name.strip()
            if name.startswith("WP_") and name[3:].isdigit():
                highest = max(highest, int(name[3:]))
        return f"WP_{highest + 1:03d}"

    def _ordered_waypoints(self) -> List[Waypoint]:
        result: List[Waypoint] = []
        for item_id in self.tree.get_children():
            waypoint = self.waypoints.get(item_id)
            if waypoint is not None:
                result.append(waypoint)
        return result

    def _tree_values(self, waypoint: Waypoint) -> tuple[str, ...]:
        return (
            waypoint.name,
            format_coordinate_dd(waypoint.latitude),
            format_coordinate_dd(waypoint.longitude),
            waypoint.datum,
            normalize_hex_color(waypoint.color),
            waypoint.description,
        )

    def _style_tree_row(self, item_id: str, waypoint: Waypoint) -> None:
        color = normalize_hex_color(waypoint.color)
        if color == DEFAULT_POINT_COLOR:
            self.tree.item(item_id, tags=())
            return
        tag = f"color_{color[1:]}"
        if tag not in self._tree_tags:
            self.tree.tag_configure(tag, background=tint_hex_color(color))
            self._tree_tags.add(tag)
        self.tree.item(item_id, tags=(tag,))

    def _update_tree_row(self, item_id: str, waypoint: Waypoint) -> None:
        self.tree.item(item_id, values=self._tree_values(waypoint))
        self._style_tree_row(item_id, waypoint)

    def _set_model(self, waypoints: Sequence[Waypoint]) -> None:
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        self.waypoints.clear()
        self._next_row_id = 1
        for waypoint in waypoints:
            item_id = f"wp_{self._next_row_id}"
            self._next_row_id += 1
            self.waypoints[item_id] = waypoint
            self.tree.insert(
                "",
                "end",
                iid=item_id,
                values=self._tree_values(waypoint),
            )
            self._style_tree_row(item_id, waypoint)
        self.tree.yview_moveto(0)
        self._update_count()

    def _find_duplicate(
        self,
        name: str,
        latitude: float,
        longitude: float,
        exclude_item_id: Optional[str] = None,
    ) -> Optional[str]:
        for item_id, waypoint in self.waypoints.items():
            if item_id == exclude_item_id:
                continue
            if waypoint_identity_matches(waypoint, name, latitude, longitude):
                return item_id
        return None

    def _set_color(self, value: Any, remember: bool = False) -> None:
        color = normalize_hex_color(value)
        self._form_color_hex = color
        self.point_color_var.set(point_color_label(color))
        self.color_swatch.configure(bg=color)
        self.color_hex_label.configure(text=color)
        if remember:
            self._default_color_hex = color
            self._config["point_color"] = color
            self._save_config()

    def _on_color_selected(self, _event: Optional[tk.Event] = None) -> None:
        color = POINT_COLOR_BY_LABEL.get(self.point_color_var.get())
        if color is not None:
            self._set_color(color, remember=True)

    def _parse_current_point(
        self,
        exclude_item_id: Optional[str] = None,
    ) -> Optional[tuple[str, float, float, str, str, str]]:
        try:
            latitude = self.lat_input.get_decimal_degrees()
        except CoordinateError as exc:
            messagebox.showerror("Ошибка широты", str(exc), parent=self.root)
            self.lat_input.focus_first()
            return None

        try:
            longitude = self.lon_input.get_decimal_degrees()
        except CoordinateError as exc:
            messagebox.showerror("Ошибка долготы", str(exc), parent=self.root)
            self.lon_input.focus_first()
            return None

        datum = self._get_datum(show_error=True)
        if datum is None:
            return None

        name = self.name_var.get().strip()
        if not name:
            name = self._next_auto_name()

        description = self.description_var.get().strip()
        color = self._form_color_hex
        duplicate_item = self._find_duplicate(
            name,
            latitude,
            longitude,
            exclude_item_id,
        )
        if duplicate_item is not None:
            messagebox.showwarning(
                "Дубликат",
                "Точка с таким названием и координатами уже есть в таблице.",
                parent=self.root,
            )
            self.tree.selection_set(duplicate_item)
            self.tree.focus(duplicate_item)
            self.tree.see(duplicate_item)
            return None

        return name, latitude, longitude, datum, description, color

    def _on_add_clicked(self) -> None:
        if self._api_busy:
            return
        if self._editing_item_id is not None:
            self._update_point_internal()
            return
        if self._current_file is None:
            messagebox.showinfo(
                "Файл не выбран",
                "Сначала откройте или создайте файл точек.",
                parent=self.root,
            )
            return
        if self.lat_input.is_blank() and self.lon_input.is_blank():
            messagebox.showwarning(
                "Нет координат",
                "Введите широту и долготу, затем добавьте точку.",
                parent=self.root,
            )
            self.lat_input.focus_first()
            return
        self._add_point_internal()

    def _add_point_internal(self) -> bool:
        if self._api_busy:
            return False
        if self._current_file is None:
            return False
        if not self._apply_current_datum(show_error=True):
            return False

        parsed = self._parse_current_point()
        if parsed is None:
            return False
        name, latitude, longitude, datum, description, color = parsed
        waypoint = Waypoint(
            name=name,
            latitude=latitude,
            longitude=longitude,
            datum=datum,
            description=description,
            color=color,
        )

        item_id = f"wp_{self._next_row_id}"
        self._next_row_id += 1
        self.waypoints[item_id] = waypoint
        self.tree.insert(
            "",
            "end",
            iid=item_id,
            values=self._tree_values(waypoint),
        )
        self._style_tree_row(item_id, waypoint)
        self.tree.selection_set(item_id)
        self.tree.focus(item_id)
        self.tree.see(item_id)

        self._update_count()
        saved = self._save_current_file()
        self._clear_inputs_after_add()
        self._refresh_action_buttons()
        return saved

    def _update_point_internal(self) -> bool:
        if self._api_busy or self._editing_item_id is None:
            return False
        if not self._apply_current_datum(show_error=True):
            return False

        item_id = self._editing_item_id
        parsed = self._parse_current_point(exclude_item_id=item_id)
        if parsed is None:
            return False
        name, latitude, longitude, datum, description, color = parsed

        previous = self.waypoints.get(item_id)
        raw_fields = previous.raw_fields if previous is not None else ()
        waypoint = Waypoint(
            name=name,
            latitude=latitude,
            longitude=longitude,
            datum=datum,
            description=description,
            color=color,
            raw_fields=raw_fields,
        )
        self.waypoints[item_id] = waypoint
        self._update_tree_row(item_id, waypoint)
        self.tree.selection_set(item_id)
        self.tree.focus(item_id)
        self.tree.see(item_id)

        self._editing_item_id = None
        self._update_count()
        self._refresh_action_buttons()
        saved = self._save_current_file()
        self._clear_inputs_after_add()
        return saved

    def _load_point_for_edit(self, item_id: str) -> None:
        if self._api_busy:
            return
        waypoint = self.waypoints.get(item_id)
        if waypoint is None:
            return

        self._editing_item_id = item_id
        self.name_var.set(waypoint.name)
        self.description_var.set(waypoint.description)
        self._set_color(waypoint.color, remember=False)
        self.lat_input.set_mode(FORMAT_DD)
        self.lon_input.set_mode(FORMAT_DD)
        self.lat_input.set_dd_value(waypoint.latitude)
        self.lon_input.set_dd_value(waypoint.longitude)

        self.tree.selection_set(item_id)
        self.tree.focus(item_id)
        self.tree.see(item_id)
        self._refresh_action_buttons()

        self.name_entry.focus_set()
        self.name_entry.selection_range(0, tk.END)

    def _on_tree_double_click(self, event: tk.Event) -> Optional[str]:
        if self._api_busy:
            return "break"
        item_id = self.tree.identify_row(event.y)
        if not item_id or item_id not in self.waypoints:
            return None
        if self._editing_item_id is not None:
            if self._editing_item_id != item_id:
                messagebox.showinfo(
                    "Редактирование",
                    "Сначала сохраните изменения или нажмите «Отмена».",
                    parent=self.root,
                )
            return "break"
        self._load_point_for_edit(item_id)
        return "break"

    def _cancel_edit(self) -> None:
        if self._api_busy or self._editing_item_id is None:
            return
        self._editing_item_id = None
        self._clear_inputs_after_add()
        self.tree.selection_remove(self.tree.selection())
        self._refresh_action_buttons()
        self.name_entry.focus_set()

    def _clear_inputs_after_add(self) -> None:
        self.name_var.set("")
        self.description_var.set("")
        self._set_color(self._default_color_hex, remember=False)
        self.lat_input.clear()
        self.lon_input.clear()
        self.name_entry.focus_set()

    def _update_count(self) -> None:
        self.count_label.configure(text=f"Точек: {len(self.waypoints)}")

    def _delete_selected(self) -> None:
        if self._api_busy:
            return
        if self._editing_item_id is not None:
            messagebox.showinfo(
                "Редактирование",
                "Сначала сохраните изменения или нажмите «Отмена».",
                parent=self.root,
            )
            return

        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(
                "Удаление точки",
                "Выберите строку в таблице.",
                parent=self.root,
            )
            return

        for item_id in selection:
            self.waypoints.pop(item_id, None)
            self.tree.delete(item_id)

        self._update_count()
        self._save_current_file()

    def _on_tree_delete(self, _event: tk.Event) -> str:
        self._delete_selected()
        return "break"

    # ------------------------------------------------------------------
    # Запуск OziExplorer и добавление точек через OziAPI.dll
    # ------------------------------------------------------------------

    def _find_ozi_api_dll(self) -> Optional[Path]:
        search_dirs: List[Path] = []
        effective = self._effective_ozi_exe()
        if effective is not None:
            search_dirs.append(effective.parent)
        elif self._configured_ozi_exe:
            try:
                search_dirs.append(Path(self._configured_ozi_exe).parent)
            except (OSError, ValueError):
                pass
        return find_ozi_api_dll(search_dirs)

    def _add_or_load_ozi(self) -> None:
        """
        Объединённое действие:

        * OziExplorer не запущен — добавляем текущую точку (если она введена),
          сохраняем файл и запускаем OziExplorer с этим файлом;
        * OziExplorer запущен — добавляем текущую точку и новые точки
          в текущий список OziExplorer через OziAPI.dll.
        """
        if self._api_busy or self._editing_item_id is not None:
            return
        if self._current_file is None:
            messagebox.showinfo(
                "Файл не выбран",
                "Сначала откройте или создайте файл точек.",
                parent=self.root,
            )
            return

        added_current = False
        if not (self.lat_input.is_blank() and self.lon_input.is_blank()):
            if not self._add_point_internal():
                return
            added_current = True

        if not is_ozi_explorer_running():
            if not added_current and not self._save_current_file():
                return
            self._launch_current_file_in_ozi()
            return

        if not self._ordered_waypoints():
            messagebox.showinfo(
                "Нет точек",
                "Список точек пуст. Введите координаты и добавьте точку.",
                parent=self.root,
            )
            self.lat_input.focus_first()
            return

        if not added_current and not self._save_current_file():
            return
        self._start_api_send()

    def _launch_current_file_in_ozi(self) -> None:
        if self._current_file is None:
            return
        try:
            launch_message = self._launch_in_ozi(self._current_file)
        except OziLaunchError as exc:
            messagebox.showerror(
                "Не удалось запустить OziExplorer",
                str(exc),
                parent=self.root,
            )
            return

        # После запуска OziExplorer уже содержит все точки файла.
        self._api_sent_names = {waypoint.name for waypoint in self.waypoints.values()}
        messagebox.showinfo(
            "OziExplorer",
            (
                f"{launch_message}\n\n"
                f"Файл:\n{self._current_file}\n"
                f"Точек: {len(self.waypoints)}"
            ),
            parent=self.root,
        )

    def _launch_in_ozi(self, wpt_path: Path) -> str:
        """Запускает OziExplorer с файлом или использует os.startfile."""
        executable = self._effective_ozi_exe()
        errors: List[str] = []

        if executable is not None:
            try:
                subprocess.Popen(
                    [str(executable), str(wpt_path)],
                    cwd=str(executable.parent),
                )
                return f"OziExplorer запущен: {executable}"
            except OSError as exc:
                errors.append(f"Не удалось запустить {executable}: {exc}")

        startfile = getattr(os, "startfile", None)
        if startfile is not None:
            try:
                startfile(str(wpt_path))
                if errors:
                    return "OziExp.exe не запущен; файл открыт через os.startfile."
                return "OziExp.exe не найден; файл открыт через os.startfile."
            except OSError as exc:
                errors.append(f"os.startfile: {exc}")
        else:
            errors.append("os.startfile недоступна в этой операционной системе.")

        raise OziLaunchError("\n".join(errors))

    def _start_api_send(self) -> None:
        if self._current_file is None:
            return
        waypoints = self._ordered_waypoints()
        if not waypoints:
            return

        api_dll = self._find_ozi_api_dll()
        if api_dll is None:
            messagebox.showerror(
                "OziAPI.dll не найдена",
                (
                    "Скачайте OziAPI.dll на странице:\n"
                    f"{OZI_API_DOWNLOAD_URL}\n\n"
                    "Положите её рядом с приложением или в папку "
                    "OziExplorer, либо задайте путь в переменной окружения "
                    f"{OZI_API_ENV}."
                ),
                parent=self.root,
            )
            return

        if find_windows_powershell32() is None:
            messagebox.showerror(
                "OziAPI",
                (
                    "Не найден 32-битный Windows PowerShell. Он нужен для "
                    "вызова 32-битной OziAPI.dll из 64-битного Python."
                ),
                parent=self.root,
            )
            return

        self._api_busy = True
        self._refresh_action_buttons()
        self.root.configure(cursor="watch")

        worker = threading.Thread(
            target=self._api_worker,
            args=(api_dll, waypoints, sorted(self._api_sent_names)),
            daemon=True,
        )
        worker.start()
        self.root.after(100, self._poll_api_result)

    def _api_worker(
        self,
        api_dll: Path,
        waypoints: List[Waypoint],
        known_sent_names: List[str],
    ) -> None:
        try:
            result = send_waypoints_via_ozi_api(
                api_dll,
                waypoints,
                known_sent_names,
            )
        except OziApiError as exc:
            result = {
                "ok": False,
                "error_code": "bridge_error",
                "error": str(exc),
                "results": [],
            }
        except Exception as exc:  # noqa: BLE001 - поток не должен терять результат
            result = {
                "ok": False,
                "error_code": "unexpected_error",
                "error": f"{type(exc).__name__}: {exc}",
                "results": [],
            }
        self._api_queue.put(result)

    def _poll_api_result(self) -> None:
        try:
            result = self._api_queue.get_nowait()
        except queue.Empty:
            self.root.after(100, self._poll_api_result)
            return

        self._api_busy = False
        self._refresh_action_buttons()
        self.root.configure(cursor="")
        self._show_api_result(result)

    def _api_error_text(self, item: Dict[str, Any]) -> str:
        error_code = str(item.get("error_code") or "")
        if error_code == "datum_not_supported":
            datum = str(item.get("datum") or "")
            return f"OziAPI не может преобразовать датум «{datum}» в WGS 84"
        if error_code == "api_timeout":
            return "OziExplorer не ответил"
        if error_code == "create_failed":
            return "OziExplorer не создал точку"
        if item.get("error"):
            return str(item["error"])
        return error_code or "неизвестная ошибка"

    def _show_api_result(self, result: Dict[str, Any]) -> None:
        if not result.get("ok"):
            error_code = str(result.get("error_code") or "")
            if error_code == "ozi_not_running":
                messagebox.showwarning(
                    "OziExplorer не запущен",
                    (
                        "Запустите OziExplorer и повторите добавление.\n\n"
                        "OziAPI добавляет точки только в уже запущенную программу."
                    ),
                    parent=self.root,
                )
                return

            error_message = str(
                result.get("error") or error_code or "неизвестная ошибка"
            )
            messagebox.showerror(
                "OziAPI",
                f"Не удалось добавить точки через OziAPI:\n\n{error_message}",
                parent=self.root,
            )
            return

        results = result.get("results") or []
        for item in results:
            if not isinstance(item, dict):
                continue
            if item.get("status") != "created":
                continue
            name = str(item.get("name") or "")
            if name:
                self._api_sent_names.add(name)

        created = sum(
            1
            for item in results
            if isinstance(item, dict) and item.get("status") == "created"
        )
        exists = sum(
            1
            for item in results
            if isinstance(item, dict) and item.get("status") == "exists"
        )
        errors = [
            item
            for item in results
            if isinstance(item, dict) and item.get("status") == "error"
        ]

        lines: List[str] = []
        if created:
            lines.append(f"Добавлено в OziExplorer: {created}.")
        if exists:
            lines.append(f"Уже были в OziExplorer (совпадение по имени): {exists}.")
        if errors:
            lines.append(f"Не удалось добавить: {len(errors)}.")
            for item in errors[:8]:
                name = str(item.get("name") or "?")
                lines.append(f"• {name}: {self._api_error_text(item)}")
            if len(errors) > 8:
                lines.append(f"… и ещё {len(errors) - 8}.")
        if not lines:
            lines.append("OziExplorer не вернул результатов.")

        message = "\n".join(lines)
        if errors:
            messagebox.showwarning("OziExplorer", message, parent=self.root)
        elif created:
            messagebox.showinfo("OziExplorer", message, parent=self.root)
        elif exists:
            messagebox.showinfo(
                "OziExplorer",
                "Новых точек нет — все уже есть в OziExplorer.",
                parent=self.root,
            )
        else:
            messagebox.showinfo("OziExplorer", message, parent=self.root)


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------


def main() -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"Не удалось запустить графический интерфейс: {exc}", file=sys.stderr)
        return 1

    OziWaypointApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
