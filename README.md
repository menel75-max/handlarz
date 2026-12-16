# Handlarz 🏷️

Ze zdjęcia do gotowego ogłoszenia w kilkanaście sekund.

Robisz zdjęcie przedmiotu. Handlarz rozpoznaje markę i model, sprawdza ceny w sieci (nowy i używany), wylicza cenę rekomendowaną i pisze tytuł, opis oraz tagi pod **Vinted, OLX, eBay i Etsy**. Każde pole skopiujesz jednym kliknięciem.

## Szybki start

```bash
cd handlarz
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # uzupełnij klucze (albo zostaw AI_PROVIDER=demo)
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Otwórz `http://localhost:8000`. Bez kluczy API aplikacja działa w **trybie demo** i zwraca przykładowe dane, więc da się przejść cały przepływ.

> **Telefon:** aparat i instalacja PWA wymagają **HTTPS**. Najprościej przez tunel, np. `cloudflared tunnel --url http://localhost:8000` albo `ngrok http 8000`. Potem otwierasz link na telefonie i wybierasz „Dodaj do ekranu głównego”.

## Limity i wsparcie

5 darmowych ogłoszeń dziennie na urządzenie. Po postawieniu kawy na [buycoffee.to/menel-records](https://buycoffee.to/menel-records) wspierający dostaje kod na 20 ogłoszeń dziennie przez 30 dni. Kody generuje twórca w panelu `/admin`, a jego hasło (`ADMIN_KEY`) wpisane w „Mam kod” wyłącza limit. Szczegóły są w [DEPLOY.md](DEPLOY.md#limity-kody-wsparcia-i-tryb-twórcy).

## Wdrożenie

Docker, Render, Railway, Fly.io, Cloud Run i własny VPS opisuje **[DEPLOY.md](DEPLOY.md)**.

## Konfiguracja (`.env`)

| Zmienna | Opis |
|---|---|
| `AI_PROVIDER` | `gemini`, `openai` lub `demo` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | klucz i model Gemini (domyślnie `gemini-3.5-flash-lite`) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | klucz i model OpenAI (domyślnie `gpt-4o-mini`) |
| `SERPAPI_KEY` | ceny z sieci. Bez klucza ceny szacuje model AI, a interfejs oznacza je jako „Szacunek AI” |
| `MAX_IMAGES`, `MAX_IMAGE_MB` | limity zdjęć |

## Jak to działa

```
[Telefon/PWA]  zdjęcia (zmniejszone do 1600 px na urządzeniu) + platforma + stan + rynek
      │  POST /api/analyze
      ▼
[FastAPI] ─► 1 wywołanie Vision-LLM ─► identyfikacja + tytuł/opis/tagi + zapasowy szacunek cen
      │
      └────► SerpApi (równolegle): Google Shopping (nowe) + OLX/Vinted/… przez site: (używane)
                 │
                 ▼
         filtr trafności → odrzucenie wartości odstających → zakresy p20/mediana/p80
                 │
                 ▼
         cena rekomendowana = mediana używanych × korekta stanu × 0,92 (szybka sprzedaż)
         (limit: poniżej ceny nowego; gdy brak danych o używanych: % ceny nowego)
```

Na całość składa się **jedno** wywołanie modelu i dwa zapytania wyszukiwania wykonywane równolegle, dzięki czemu wynik przychodzi zwykle w 5–15 s.

## Struktura

```
app/
  main.py      API (FastAPI), normalizacja zdjęć, serwowanie PWA
  ai.py        prompt + dostawcy: Gemini, OpenAI, Demo
  limits.py    dzienne limity, kody wsparcia (HMAC), liczniki w pamięci / Redis
  pricing.py   SerpApi, parsowanie cen (zł/€/£/$), statystyka, cena rekomendowana
  models.py    modele danych, rynki, style platform
  config.py    konfiguracja z .env
static/        PWA: index.html, app.js, styles.css, sw.js, manifest, ikony
tests/         pytest (logika cen, API w trybie demo, mock SerpApi)
```

Testy: `pip install -r requirements-dev.txt && python -m pytest -q`.

## Pomysły na dalszy rozwój (droga do SaaS)

- Konta użytkowników i limity (np. 10 ogłoszeń dziennie za darmo, subskrypcja bez limitu)
- Tryb seryjny: kolejka wielu przedmiotów i eksport do CSV
- Wtyczka do przeglądarki, która wypełnia formularz Vinted/OLX automatycznie
- Usuwanie tła i poprawa jasności zdjęć
- Cache wyników cen per produkt (mniejsze koszty SerpApi)
- Historia sprzedaży: porównanie ceny rekomendowanej z faktyczną ceną sprzedaży
