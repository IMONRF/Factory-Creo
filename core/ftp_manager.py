"""
FTP-менеджер для vsftpd с виртуальными пользователями.

Требования на сервере (один раз):
  apt install vsftpd libpam-pwdfile apache2-utils

/etc/vsftpd.conf (минимум):
  listen=YES
  anonymous_enable=NO
  local_enable=YES
  write_enable=YES
  chroot_local_user=YES
  allow_writeable_chroot=YES
  virtual_use_local_privs=YES
  pam_service_name=vsftpd_virtual
  user_sub_token=$USER
  local_root=/path/to/sessions/$USER   # ← vsftpd подставит имя юзера
  pasv_min_port=40000
  pasv_max_port=40100
  pasv_address=YOUR_PUBLIC_IP

/etc/pam.d/vsftpd_virtual:
  auth required pam_pwdfile.so pwdfile /etc/vsftpd/virtual_users.htpasswd
  account required pam_permit.so
"""

import subprocess
import os
from pathlib import Path
from config import (
    FTP_HOST, FTP_PORT, FTP_PUBLIC_HOST,
    FTP_VIRTUAL_USERS_FILE, FTP_CHROOT_ROOT, SESSIONS_ROOT
)


class FTPManager:

    def __init__(self):
        self.htpasswd_file = Path(FTP_VIRTUAL_USERS_FILE)
        self.htpasswd_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.htpasswd_file.exists():
            self.htpasswd_file.touch()

    # ---------- создание юзера ----------

    def create_user(self, username: str, password: str, folder_path: str):
        """
        Создаёт виртуального FTP-пользователя привязанного к папке сессии.
        username  — обычно folder_name сессии (уже уникальный)
        password  — случайный пароль, генерируется в session при создании
        folder_path — абсолютный путь к папке сессии
        """
        # 1. Добавляем запись в htpasswd (bcrypt)
        #    htpasswd -b -B FILE user password
        subprocess.run(
            ["htpasswd", "-b", "-B", str(self.htpasswd_file), username, password],
            check=True, capture_output=True
        )

        # 2. Создаём симлинк: sessions/{username} → папка сессии
        #    vsftpd будет chroot-ить юзера в sessions/{username}
        link = Path(FTP_CHROOT_ROOT) / username
        if not link.exists():
            link.symlink_to(folder_path)

        # 3. Перезапускаем vsftpd чтобы подхватил нового юзера
        self._reload_vsftpd()

    # ---------- удаление юзера (сессия завершена) ----------

    def remove_user(self, username: str):
        """
        Удаляет виртуального FTP-пользователя.
        После этого подключиться с его кредами невозможно.
        """
        # Убираем из htpasswd
        subprocess.run(
            ["htpasswd", "-D", str(self.htpasswd_file), username],
            capture_output=True  # не кидаем исключение если юзера нет
        )

        # Убираем симлинк
        link = Path(FTP_CHROOT_ROOT) / username
        if link.is_symlink():
            link.unlink()

        self._reload_vsftpd()

    # ---------- вспомогательное ----------

    def _reload_vsftpd(self):
        """Перечитывает конфиг vsftpd без обрыва текущих соединений."""
        try:
            subprocess.run(["systemctl", "reload", "vsftpd"], check=True, capture_output=True)
        except subprocess.CalledProcessError:
            # На локале может не быть systemctl — игнорируем
            pass

    def connection_string(self, username: str, password: str) -> str:
        """
        Возвращает строку подключения для сотрудника.
        Пример: ftp://a7k2m_123456789_работает:pass@1.2.3.4:21
        """
        return f"ftp://{username}:{password}@{FTP_PUBLIC_HOST}:{FTP_PORT}"

    def filezilla_hint(self, username: str, password: str) -> str:
        """Инструкция для сотрудника (в TG-сообщение)."""
        return (
            f"📁 *Dostęp do folderu przez FTP*\n\n"
            f"Host: `{FTP_PUBLIC_HOST}`\n"
            f"Port: `{FTP_PORT}`\n"
            f"Login: `{username}`\n"
            f"Hasło: `{password}`\n\n"
            f"Użyj FileZilli lub innego klienta FTP.\n"
            f"Dostęp wygasa po zakończeniu sesji."
        )


ftp_manager = FTPManager()
