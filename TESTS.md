# Weryfikacja Creo Factory

10 grudnia 2026 r., macOS ARM64, Python 3.12. Skontrolowano wcześniejszy przebieg wieloetapowy i późniejszą wersję z `POST /creative/make`, w której jedno zgłoszenie uruchamia całą kompozycję. Lokalizacja i poprawki znajdują się w osobnej kopii wydania.

| Sprawdzenie | Wynik |
| --- | --- |
| Instalacja z `requirements.txt` w czystym środowisku | Zainstalowano 75 pakietów. `uv pip check` potwierdził zgodność. |
| `python -m unittest discover -s tests -v` | 4/4. Sprawdzono dostęp do API, zgodność starszych etapów ze stanem sesji, polskie komunikaty, przesłanie JPG i obsługę błędu oraz odczyt wyłącznie warstw z bieżącej sesji przy symulowanym Codex CLI. |
| Rzeczywisty Pollinations, „Organizacja biurka” | HTTP 200 po 280 s, wliczając pierwsze pobranie modelu. Brief z trzema produktami, osobne warstwy, JPG 1000 × 1500 i polski opis. |
| `run_local.py`, „Kącik do czytania” | FastAPI odpowiedział przez port lokalny. Aktualizacja aiogram → rzeczywisty Pollinations → rembg → kompozycja → wywołanie `send_photo` w transporcie testowym. W 61 s powstał JPG 1000 × 1500 z opisem. W briefie były trzy produkty. PNG miał przezroczyste i nieprzezroczyste piksele, a podpis odpowiadał plikowi TXT. |

Telegram był symulowany w obu testach integrujących bota. Tryby wymagające kont lub osobnych usług (rzeczywisty Telegram, Codex CLI, OpenAI, Apify, FTP i n8n) pozostały poza testem sieciowym. Konfiguracje Docker Compose zachowano, bez uruchamiania kontenerów.

Wydanie zawiera kod, dwie ilustracyjne warstwy bez metadanych i dokumentację. Dane uruchomieniowe, historia wcześniejszych wersji, pliki sesji, zaproszenia i rzeczywiste wartości `.env` są poza wydaniem.
