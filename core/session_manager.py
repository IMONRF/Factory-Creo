import os
import random
import string
import shutil
from pathlib import Path
from config import SESSIONS_ROOT


def _rand5() -> str:
    """5 случайных символов (буквы + цифры, нижний регистр)."""
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=5))


def session_folder_name(tg_id: int, status: str = "работает") -> str:
    """
    Имя папки сессии: {5rand}_{tg_id}_{status}
    Пример: a7k2m_123456789_работает
    """
    return f"{_rand5()}_{tg_id}_{status}"


class SessionManager:
    """Управление жизненным циклом сессий сотрудников."""

    def __init__(self):
        self.root = Path(SESSIONS_ROOT)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- создание ----------

    def create(self, tg_id: int) -> dict:
        """
        Создаёт папку сессии и возвращает мета-данные.
        {
            "folder_name": "a7k2m_123456789_работает",
            "path": "/abs/path/to/sessions/a7k2m_123456789_работает",
            "tg_id": 123456789,
            "status": "работает"
        }
        """
        folder_name = session_folder_name(tg_id, "работает")
        path = self.root / folder_name
        path.mkdir(parents=True, exist_ok=True)

        # Создаём подпапки для каждого этапа пайплайна
        for sub in ["01_sets", "02_styled", "03_parsed", "04_processed", "05_final"]:
            (path / sub).mkdir(exist_ok=True)

        return {
            "folder_name": folder_name,
            "path": str(path.resolve()),
            "tg_id": tg_id,
            "status": "работает",
        }

    # ---------- переименование статуса ----------

    def set_status(self, folder_name: str, new_status: str) -> str:
        """
        Переименовывает папку меняя статус.
        Возвращает новое имя папки.
        """
        old_path = self.root / folder_name
        if not old_path.exists():
            raise FileNotFoundError(f"Сессия {folder_name!r} не найдена")

        # Парсим старое имя: rand_tgid_status
        parts = folder_name.split("_", 2)           # максимум 3 части
        rand_part = parts[0]
        tg_id_part = parts[1]
        new_folder = f"{rand_part}_{tg_id_part}_{new_status}"

        new_path = self.root / new_folder
        old_path.rename(new_path)
        return new_folder

    def finish(self, folder_name: str) -> str:
        """Меняет статус на 'готово'. Возвращает новое имя."""
        return self.set_status(folder_name, "готово")

    # ---------- поиск ----------

    def find_active(self, tg_id: int) -> str | None:
        """Ищет активную (работает) сессию сотрудника."""
        suffix = f"_{tg_id}_работает"
        for item in self.root.iterdir():
            if item.is_dir() and item.name.endswith(suffix):
                return item.name
        return None

    def get_path(self, folder_name: str) -> Path:
        return self.root / folder_name

    def stage_path(self, folder_name: str, stage: str) -> Path:
        """
        stage: '01_sets' | '02_styled' | '03_parsed' | '04_processed' | '05_final'
        """
        return self.root / folder_name / stage

    # ---------- удаление ----------

    def delete(self, folder_name: str):
        """Полностью удаляет папку сессии (например, после истечения срока)."""
        path = self.root / folder_name
        if path.exists():
            shutil.rmtree(path)


# Singleton
session_manager = SessionManager()
