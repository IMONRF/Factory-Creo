# Creo Factory

Creo Factory przygotowuje pionową kreację do Pinteresta. W prywatnym czacie Telegram użytkownik wysyła temat i otrzymuje plik JPG 1000 × 1500 z opisem. FastAPI przygotowuje brief, generuje osobno scenę i grupę produktów, usuwa tło z produktów i składa obraz z typografią za pomocą Pillow.

## Uruchomienie lokalne

Wymagany jest Python 3.12. Na pierwsze usuwanie tła przez rembg trzeba mieć połączenie z Internetem, aby pobrać model U²-Net (ok. 176 MB). Bot korzysta ze skonfigurowanego konta Telegram i przesyła temat do Pollinations.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

W `.env` wpisz token z BotFather, numeryczny identyfikator swojego konta Telegram i losowy `API_SECRET`. Sekret można wygenerować poleceniem `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Następnie uruchom `python run_local.py`, otwórz prywatny czat bota, wyślij `/start` i wpisz temat, np. „Organizacja biurka”. Zewnętrzny generator może opóźnić odpowiedź. Pliki sesji powstają lokalnie w `sessions/`.

## API i tryby

- `GET /health` sprawdza dostępność serwera. Sam serwer uruchamia polecenie `python -m uvicorn main:app --host 127.0.0.1 --port 8000`.
- `POST /creative/make` przyjmuje `tg_id` i `niche` (2–100 znaków) oraz nagłówek `X-Secret`. Zwraca `photo`, `headline` i `description`. `photo` jest lokalną ścieżką używaną przez bota.
- `CREO_IMAGE_ENGINE=classic` wybiera Pollinations. Obrazy w dostępnym bez klucza trybie mogą zawierać znak wodny. Jeśli usługa tekstowa nie zwróci listy produktów, serwer składa kreację z samej sceny.
- Wariant `codex` wymaga lokalnej aplikacji i aktywnej sesji Codex. Używa lokalnego agenta, któremu przekazuje temat. Uruchamiaj go wyłącznie dla własnych, zaufanych danych. Tryb `classic` jest domyślny.
- Starsze endpointy `/session/*` i `/pipeline/*` nadal obsługują wieloetapowy przebieg. `CREO_EDITORIAL_SOURCE=sample` używa ilustracyjnych warstw z `assets/` dla tematu `Desk Organization`. Ustawienia `openai` i `off` korzystają z odrębnych integracji. Dane dostępowe wpisuje się lokalnie w `.env`. FTP oraz zaproszenia dla gości są domyślnie wyłączone.

## Testy

```sh
python -m unittest discover -s tests -v
```

Testy lokalne sprawdzają API i autoryzację, starszy przebieg na przykładowych warstwach oraz przekazanie polskiego tematu przez aiogram do FastAPI i zwrot JPG z podpisem. Testy podstawiają transport Telegrama i usługi generowania. Wyniki osobnego połączenia z generatorem opisano w [TESTS.md](TESTS.md).

## Plany rozwoju

Obecnie bot tworzy jeden format pinu: scenę z prawdziwymi produktami (styl „Shop the Look”).

Następny krok: pozostałe formaty z katalogu (22 formaty, złożoność 1–4), m.in. karta produktu, Top-5 / Top-10, Starter Pack, Gift Guide, Checklist, Before / After, Comparison. Bot sam wybierze format na podstawie tematu.

Planowane jest też wyszukiwanie produktów na Amazon z filtrem: ocena od 4.0 i duża liczba opinii.
