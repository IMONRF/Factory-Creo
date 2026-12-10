import os
from dotenv import load_dotenv

load_dotenv()

# --- Telegram ---
BOT_TOKEN = os.getenv("BOT_TOKEN")           # токен бота от BotFather
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID") or 0)  # единственный tg id которому разрешён бот

# --- FastAPI ---
API_HOST = os.getenv("API_HOST", "0.0.0.0")
API_PORT = int(os.getenv("API_PORT", 8000))
API_SECRET = os.getenv("API_SECRET")  # внутренний секрет между ботом и сервером

# --- Сессии ---
SESSIONS_ROOT = os.getenv("SESSIONS_ROOT", "./sessions")  # корневая папка всех сессий

# --- FTP ---
FTP_HOST = os.getenv("FTP_HOST", "127.0.0.1")
FTP_PORT = int(os.getenv("FTP_PORT", 21))
FTP_PASV_MIN = int(os.getenv("FTP_PASV_MIN", 40000))
FTP_PASV_MAX = int(os.getenv("FTP_PASV_MAX", 40100))
FTP_VIRTUAL_USERS_FILE = os.getenv("FTP_VIRTUAL_USERS_FILE", "./runtime/ftp/users")
FTP_CHROOT_ROOT = os.getenv("FTP_CHROOT_ROOT", "./sessions")  # vsftpd chroot = SESSIONS_ROOT
FTP_PUBLIC_HOST = os.getenv("FTP_PUBLIC_HOST", "127.0.0.1")  # публичный IP/домен для сотрудника

# --- AI ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
REPLICATE_API_TOKEN = os.getenv("REPLICATE_API_TOKEN")
REMOVE_BG_API_KEY = os.getenv("REMOVE_BG_API_KEY")
APIFY_API_TOKEN = os.getenv("APIFY_API_TOKEN")

# --- Генерация ---
SETS_COUNT_MIN = int(os.getenv("SETS_COUNT_MIN", 200))
SETS_COUNT_MAX = int(os.getenv("SETS_COUNT_MAX", 500))

# --- Pinterest форматы (таблица) ---
PINTEREST_FORMATS = [
    {"name": "Карточка товара",          "complexity": 1, "desc": "Товар + фон + текст"},
    {"name": "Amazon Bestsellers",       "complexity": 1, "desc": "Сетка товаров"},
    {"name": "Budget Picks",             "complexity": 1, "desc": "Дешёвые товары"},
    {"name": "Top-10 / Top-5",           "complexity": 1, "desc": "5–10 товаров"},
    {"name": "Essentials / Must-have",   "complexity": 1, "desc": "Обязательные вещи"},
    {"name": "Aesthetic Grid",           "complexity": 1, "desc": "Коллаж темы"},
    {"name": "Starter Pack",             "complexity": 2, "desc": "Набор под интерес"},
    {"name": "Gift Guide / Ideas",       "complexity": 2, "desc": "Подарки"},
    {"name": "For ... people",           "complexity": 2, "desc": "Под тип людей"},
    {"name": "Seasonal Picks",           "complexity": 2, "desc": "Под сезон"},
    {"name": "Starter Tools",            "complexity": 2, "desc": "Инструменты новичка"},
    {"name": "One product — many uses",  "complexity": 2, "desc": "1 товар в сценах"},
    {"name": "Checklist",                "complexity": 2, "desc": "Список + фото"},
    {"name": "Shop the Look",            "complexity": 3, "desc": "Интерьер + товары"},
    {"name": "Setups",                   "complexity": 3, "desc": "Зона + товары"},
    {"name": "Problem → Solution",       "complexity": 3, "desc": "Боль → товар"},
    {"name": "Comparison",               "complexity": 3, "desc": "A vs B"},
    {"name": "Dupes",                    "complexity": 3, "desc": "Дорогой vs аналог"},
    {"name": "Upgrade your ...",         "complexity": 3, "desc": "Было/стало"},
    {"name": "Mini Guide",               "complexity": 3, "desc": "Картинка-гайд"},
    {"name": "Before / After",           "complexity": 4, "desc": "Реалистично"},
    {"name": "Mistakes + товар",         "complexity": 4, "desc": "Ошибка vs правильно"},
]
