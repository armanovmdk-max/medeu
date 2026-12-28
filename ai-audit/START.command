#!/bin/bash
# One double click on macOS (or ./START.command on Linux): installs what is missing, starts the program and opens the browser.
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
check='import sys; assert (3, 11) <= sys.version_info[:2] < (3, 14)'
stop() { echo; echo "$1"; exit 1; }

want="$(cksum < requirements.txt) $PWD"
if [ "$(cat .venv/installed.txt 2>/dev/null)" != "$want" ] || ! .venv/bin/python -c "$check" 2>/dev/null; then
  py=""
  for p in python3.12 python3.13 python3.11 python3 /usr/local/bin/python3 /opt/homebrew/bin/python3; do
    if command -v "$p" >/dev/null && "$p" -c "$check" 2>/dev/null; then py="$p"; break; fi
  done
  if [ -z "$py" ]; then
    command -v open >/dev/null && open "https://www.python.org/downloads/macos/"
    stop "Для работы нужен бесплатный Python 3.12. Установите его с python.org и запустите START ещё раз."
  fi
  echo "Первый запуск: устанавливаю программу. Это займёт несколько минут, нужен интернет."
  "$py" -m venv --clear .venv || stop "Не удалось подготовить папку .venv."
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt || stop "Не удалось скачать части программы. Проверьте интернет и запустите START ещё раз."
  echo "$want" > .venv/installed.txt
fi
exec .venv/bin/python -m audit start "$@"
