"""How the data of clients is kept on this computer: a short list with what to do."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from audit.core import backup, phone
from audit.core.config import get_settings
from audit.db.models import Connection
from audit.db.session import session_scope


def report() -> list[dict[str, Any]]:
    s, out = get_settings(), []

    def add(title: str, state: str, text: str) -> None:
        out.append({"title": title, "state": state, "text": text})

    if s.local and not s.cookie_secure and phone.saved().get("on"):
        add("Доступ к программе", "warn", "Программа открыта и для телефонов в вашей сети Wi-Fi, без шифрования. Включайте это только в своей сети с паролем. В кафе и гостиницах выключайте: Настройки → На телефоне.")
    elif s.local:
        add("Доступ к программе", "good", "Программа открывается только на этом компьютере.")
    elif s.cookie_secure:
        add("Доступ к программе", "good", "Программа открыта для сети, вход защищён HTTPS.")
    else:
        add("Доступ к программе", "bad", "Программа открыта для сети без HTTPS: пароли и данные идут в открытом виде. Поставьте HTTPS-прокси и включите AUDIT_COOKIE_SECURE=true.")

    if os.name == "posix":
        closed = not s.data_dir.stat().st_mode & 0o077
        add("Папка с данными", "good" if closed else "warn", f"{s.data_dir}: " + ("другие пользователи компьютера её не видят." if closed else "её видят другие пользователи компьютера. Закройте доступ: chmod 700."))
    else:
        add("Папка с данными", "info", f"{s.data_dir}: храните её в папке своего пользователя, тогда другие пользователи компьютера её не увидят.")

    if s.secret_key and s.secret_key.get_secret_value():
        add("Пароли и ключи", "good", "Пароли 1С, iiko и ключ Claude зашифрованы. Главный ключ задан отдельно от данных.")
    else:
        add("Пароли и ключи", "good", "Пароли 1С, iiko и ключ Claude зашифрованы. Главный ключ лежит в data/master.key и не входит в резервные копии.")
    add("Документы и база", "info", "Документы и база лежат на диске как обычные файлы. Включите шифрование диска: BitLocker в Windows, FileVault в macOS, LUKS в Linux. Тогда с украденного компьютера их не прочитать.")

    with session_scope() as db:
        conns = list(db.scalars(select(Connection).where(Connection.system != "folder")))
    plain = [c.name for c in conns if c.base_url.startswith("http://")]
    add("Подключения к 1С и iiko", "warn" if plain else "good", (f"Без HTTPS: {', '.join(plain)}. Пароль и данные идут в открытом виде. Это допустимо только внутри своей сети или VPN." if plain else "Программа отправляет только запросы на чтение, запись заблокирована."))

    last = max((datetime.fromisoformat(b["created_at"]) for b in backup.listing()), default=None)
    if not s.backup_hours:
        add("Резервные копии", "warn", "Автоматические копии выключены (AUDIT_BACKUP_HOURS=0).")
    elif last and datetime.now(timezone.utc) - last > timedelta(hours=2 * s.backup_hours):
        add("Резервные копии", "warn", f"Последняя копия сделана {last.astimezone():%d.%m.%Y %H:%M}. Программа давно не работала: создайте копию сейчас.")
    elif last:
        add("Резервные копии", "good", f"Последняя копия сделана {last.astimezone():%d.%m.%Y %H:%M}. Копии лежат на этом же диске: раз в неделю переносите папку backups на другой носитель.")
    else:
        add("Резервные копии", "info", f"Копий пока нет. Первая появится через {s.backup_hours} ч работы программы.")
    return out
