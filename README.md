# OziExplorer Waypoint Builder

[![CI](https://github.com/kotomoran/ozi-wpt-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/kotomoran/ozi-wpt-builder/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Настольное приложение для Windows для ведения файлов путевых точек
OziExplorer (`.wpt`), быстрого ввода координат и работы с OziExplorer
через `OziAPI.dll`.

Текущая версия: **1.0.1**. Версия отображается в заголовке главного окна;
история изменений ведётся в [CHANGELOG.md](CHANGELOG.md).

## Возможности

- выбор существующего или создание нового файла `.wpt` при запуске;
- автосохранение точек, датума и кодировки в текущий файл;
- ввод координат в DD, DD°MM.mmmm′ и DD°MM′SS.ssss″;
- проверка дубликатов по названию и координатам;
- выбор цвета точки с отображением в таблице;
- редактирование точки двойным кликом;
- добавление введённой точки при нажатии «Сохранить»;
- интеграция с OziExplorer:
  - если OziExplorer не запущен — файл открывается в нём запуском `OziExp.exe`;
  - если запущен — точки добавляются в текущий список через `OziAPI.dll`;
- настройка пути к `OziExp.exe`;
- Enter на кнопках и в полях ввода, Tab после широты к выбору формата долготы.

## Требования

- Windows;
- Python 3.12 (используется только стандартная библиотека, включая
  `tkinter`; устанавливать дополнительные Python-пакеты не нужно);
- OziExplorer — для запуска и интеграции;
- `OziAPI.dll` — для добавления точек в уже запущенный OziExplorer;
  скачать на [странице OziAPI](https://www.oziexplorer4.com/oziapi/oziapi.html).

## Запуск

```powershell
python ozi_wpt_builder.py
```

При первом запуске приложение предложит открыть существующий или создать
новый файл `.wpt`.

### OziAPI.dll

`OziAPI.dll` — сторонняя 32-битная библиотека OziExplorer, поэтому она
не входит в репозиторий. Скачайте её на странице
[OziAPI](https://www.oziexplorer4.com/oziapi/oziapi.html) и положите рядом с
`ozi_wpt_builder.py` (или в папку OziExplorer). Приложение также ищет DLL
по переменной окружения `OZIAPI_DLL`.

Путь к `OziExp.exe` задаётся в окне приложения кнопкой
«Путь к OziExp.exe…» и сохраняется в
`%APPDATA%\OziWptBuilder\config.json`.

## Версионирование

- Версия приложения хранится в константе `APP_VERSION` в
  `ozi_wpt_builder.py`.
- Нумерация версий — `MAJOR.MINOR.PATCH`.
- Перед выпуском новой версии нужно изменить `APP_VERSION` и добавить
  раздел в [CHANGELOG.md](CHANGELOG.md).
- Версия в заголовке окна формируется автоматически из `APP_VERSION`.

## Проверка кода

При push и pull request в GitHub Actions запускается
[workflow CI](.github/workflows/ci.yml): `ruff check`,
`ruff format --check` и компиляция `ozi_wpt_builder.py`.

Локально те же проверки можно выполнить так:

```powershell
python -m pip install ruff==0.15.13
ruff check .
ruff format --check .
python -m py_compile ozi_wpt_builder.py
```

## Лицензия

Проект распространяется под лицензией MIT — см. [LICENSE](LICENSE).
