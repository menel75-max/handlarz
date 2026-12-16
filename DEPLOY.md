# Wdrożenie Handlarza

Aplikacja to jeden kontener Docker (FastAPI serwuje API i PWA), bez bazy danych.
Na telefonie **aparat i instalacja PWA działają tylko przez HTTPS**. Każda z opisanych platform daje HTTPS automatycznie.

## Zmienne środowiskowe

| Zmienna | Wymagana | Przykład |
|---|---|---|
| `AI_PROVIDER` | tak | `gemini` / `openai` / `demo` |
| `GEMINI_API_KEY` | przy `gemini` | klucz z https://aistudio.google.com/apikey |
| `OPENAI_API_KEY` | przy `openai` | klucz z https://platform.openai.com/api-keys |
| `SERPAPI_KEY` | nie (zalecana) | klucz z https://serpapi.com – ceny z sieci |
| `GEMINI_MODEL` / `OPENAI_MODEL` | nie | nadpisanie modelu |

| `ADMIN_KEY` | zalecana | Twoje hasło twórcy: panel `/admin` i tryb bez limitu |
| `CODE_SECRET` | zalecana | sekret podpisujący kody wsparcia (w Renderze generowany automatycznie) |
| `FREE_DAILY_LIMIT` / `SUPPORTER_DAILY_LIMIT` / `SUPPORTER_CODE_DAYS` | nie | 5 / 20 / 30 |
| `REDIS_URL` | nie (zalecana) | trwałe liczniki limitów – Render Key Value |
| `REVOKED_CODES` | nie | unieważnione kody, po przecinku |

> Klucze wpisuj jako **sekrety** w panelu platformy, nigdy do repozytorium.

---

## 1. Lokalnie w Dockerze (test)

```bash
cp .env.example .env        # uzupełnij klucze
docker compose up --build
# → http://localhost:8000   (zdrowie: http://localhost:8000/healthz)
```

Bez Compose:
```bash
docker build -t handlarz .
docker run -p 8000:8000 --env-file .env handlarz
```

Aby przetestować na telefonie bez wdrażania, wystaw lokalny serwer przez tunel HTTPS:
`cloudflared tunnel --url http://localhost:8000` (lub `ngrok http 8000`).

---

## 2. Render.com (najprościej, darmowy plan)

Repozytorium zawiera gotowy `render.yaml`.

1. Zaloguj się na https://render.com kontem GitHub.
2. **New → Blueprint** → wybierz repozytorium `handlarz` → **Apply**.
3. Render zapyta o wartości `GEMINI_API_KEY` i `SERPAPI_KEY`. Wklej klucze.
4. Po kilku minutach dostaniesz adres `https://handlarz-xxxx.onrender.com`.

Każdy push na `main` wdraża aplikację automatycznie.
Na darmowym planie usługa zasypia po okresie bezczynności, więc pierwsze otwarcie po przerwie trwa dłużej. Na płatnym planie tego nie ma.

---

## 3. Railway

1. https://railway.com → **New Project → Deploy from GitHub repo** → `handlarz`.
2. Railway sam wykryje `Dockerfile`.
3. Zakładka **Variables**: dodaj `AI_PROVIDER`, `GEMINI_API_KEY`, `SERPAPI_KEY`.
4. **Settings → Networking → Generate Domain**. Dostaniesz publiczny adres HTTPS.

---

## 4. Fly.io (region Warszawa)

Repozytorium zawiera `fly.toml` (region `waw`, maszyna usypiana, gdy nikt nie korzysta).

```bash
# instalacja CLI: https://fly.io/docs/flyctl/install/
fly auth login
fly launch --copy-config --no-deploy        # jeśli nazwa "handlarz" zajęta, podaj inną
fly secrets set GEMINI_API_KEY=... SERPAPI_KEY=...
fly deploy
fly open
```

---

## 5. Google Cloud Run

```bash
gcloud run deploy handlarz \
  --source . \
  --region europe-central2 \
  --allow-unauthenticated \
  --set-env-vars AI_PROVIDER=gemini \
  --set-secrets GEMINI_API_KEY=gemini-key:latest,SERPAPI_KEY=serpapi-key:latest
```
(sekrety wcześniej utwórz w Secret Manager: `gcloud secrets create gemini-key --data-file=-`).

---

## 6. Własny serwer VPS (Docker + Caddy, automatyczny HTTPS)

Potrzebujesz domeny wskazującej rekordem A na IP serwera.

`docker-compose.prod.yml`:
```yaml
services:
  handlarz:
    build: .
    env_file: .env
    restart: unless-stopped
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    command: caddy reverse-proxy --from handlarz.twojadomena.pl --to handlarz:8000
    volumes: ["caddy_data:/data"]
    restart: unless-stopped
volumes:
  caddy_data:
```
```bash
git clone https://github.com/menel75-max/handlarz.git && cd handlarz
cp .env.example .env && nano .env
docker compose -f docker-compose.prod.yml up -d --build
```
Caddy sam wystawi certyfikat Let's Encrypt.

---

## Po wdrożeniu: checklista

- [ ] `https://<adres>/healthz` zwraca `{"status":"ok"}`
- [ ] W prawym górnym rogu aplikacji **nie** ma plakietki „tryb demo” (czyli klucz AI działa)
- [ ] Plakietka pokazuje „AI + ceny z sieci” (czyli SerpApi działa)
- [ ] Na telefonie: zrób zdjęcie, sprawdź wynik, a potem w menu przeglądarki wybierz **Dodaj do ekranu głównego**

## Limity, kody wsparcia i tryb twórcy

- **Bez kodu:** 5 ogłoszeń dziennie na urządzenie (licznik zeruje się o północy czasu polskiego).
- **Kod wsparcia:** 20 ogłoszeń dziennie, ważny 30 dni. Kody generujesz w panelu **`https://<adres>/admin`**
  (logowanie hasłem `ADMIN_KEY`) i wysyłasz osobie, która postawiła kawę – przycisk *Kopiuj wiadomość* przygotuje gotowy tekst.
- **Ty (twórca):** w aplikacji kliknij **Mam kod** i wpisz `ADMIN_KEY` → bez limitu na tym urządzeniu.

### Trwałe liczniki (zalecane): Render Key Value
Bez tego liczniki są w pamięci i zerują się, gdy darmowa usługa zaśnie lub się zrestartuje.
1. W Renderze: **New → Key Value**, nazwa `handlarz-limits`, plan **Free**, ten sam region co aplikacja → **Create**.
2. Skopiuj **Internal Key Value URL** (zaczyna się od `redis://`).
3. Usługa *handlarz* → **Environment** → dodaj `REDIS_URL` = skopiowany adres → **Save Changes**.
4. W panelu `/admin` na dole powinno pojawić się: „Liczniki zapisywane w bazie Key Value”.

## Koszty i bezpieczeństwo

- Każda analiza to **1 wywołanie modelu AI + 2 zapytania SerpApi**. Darmowy plan SerpApi ma miesięczny limit zapytań, więc przy większym ruchu potrzebny jest płatny plan albo cache cen.
- Dzienne limity chronią Twoje klucze API przed nadmiernym zużyciem. Najpewniejsze zabezpieczenie kosztów: **nie podpinaj karty** w Google AI Studio i SerpApi – po wyczerpaniu darmowego limitu usługa po prostu przestanie odpowiadać, ale nic nie zapłacisz.
- `ADMIN_KEY` traktuj jak hasło: długie, nieużywane nigdzie indziej. Po 10 błędnych próbach z jednego adresu IP logowanie i kody są blokowane na godzinę.
