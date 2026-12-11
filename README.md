# Creo Factory

Creo Factory przygotowuje pionową kreację do Pinteresta. W prywatnym czacie Telegram użytkownik wysyła temat i otrzymuje plik JPG 1000 × 1500 z opisem. W domyślnym trybie `real` FastAPI przygotowuje brief z 3 produktami, wyszukuje ich prawdziwe zdjęcia (Apify, Google Images), usuwa tło (rembg), Codex rysuje scenę i ustawia w niej produkty w jej perspektywie, a program sprawdza, czy produkty są zgodne ze zdjęciami (jeśli nie, nakłada zdjęcia bez zmian), i dodaje typografię za pomocą Pillow. Kroki odpowiadają „Instrukcji SOP” w dokumencie Creo_Factory_Pinterest.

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
- `CREO_IMAGE_ENGINE=real` (domyślnie w `.env.example`) używa prawdziwych zdjęć produktów: wymaga `APIFY_API_TOKEN` w `.env` oraz lokalnej aplikacji Codex.
- `CREO_IMAGE_ENGINE=classic` wybiera Pollinations. Obrazy w dostępnym bez klucza trybie mogą zawierać znak wodny. Jeśli usługa tekstowa nie zwróci listy produktów, serwer składa kreację z samej sceny.
- Wariant `codex` wymaga lokalnej aplikacji i aktywnej sesji Codex. Używa lokalnego agenta, któremu przekazuje temat. Uruchamiaj go wyłącznie dla własnych, zaufanych danych. Bez ustawienia `CREO_IMAGE_ENGINE` działa tryb `classic`.
- Starsze endpointy `/session/*` i `/pipeline/*` nadal obsługują wieloetapowy przebieg. `CREO_EDITORIAL_SOURCE=sample` używa ilustracyjnych warstw z `assets/` dla tematu `Desk Organization`. Ustawienia `openai` i `off` korzystają z odrębnych integracji. Dane dostępowe wpisuje się lokalnie w `.env`. FTP oraz zaproszenia dla gości są domyślnie wyłączone.

## Testy

```sh
python -m unittest discover -s tests -v
```

Testy lokalne sprawdzają API i autoryzację, starszy przebieg na przykładowych warstwach oraz przekazanie polskiego tematu przez aiogram do FastAPI i zwrot JPG z podpisem. Testy podstawiają transport Telegrama i usługi generowania. Wyniki osobnego połączenia z generatorem opisano w [TESTS.md](TESTS.md).

## Plany rozwoju

Obecnie bot tworzy jedną kreację na temat w jednym formacie: scenę z prawdziwymi produktami (styl „Shop the Look”). Możliwy dalszy rozwój:

- Seria ok. 500 koncepcji zestawów w obrębie niszy zamiast jednej kreacji na temat.
- Udział człowieka przy składaniu grafiki: wybór tła lub efektów.
- Wybór formatu: pojedynczy produkt, siatka, zestaw tematyczny oraz pozostałe formaty z katalogu (22 formaty, złożoność 1–4), m.in. karta produktu, Top-5 / Top-10, Starter Pack, Gift Guide, Checklist, Before / After, Comparison. Bot sam wybierze format na podstawie tematu.
- Pełna karta produktu (marka, cena, rabat, ocena, prawa do zdjęcia) dzięki wyszukiwaniu produktów na Amazon z filtrem: ocena od 4.0 i duża liczba opinii.
