# ap-gra

Gra przygodowa czytana na głos, dla użytkowników AP (Assistive-Prototypes): scena → 3-4 opcje wybierane skanowaniem → kolejna scena; rozgałęzienia, zbiegi ścieżek, kilka zakończeń. Gry (jeden serwer, każda w `scenariusz/<id>.md`):
- **"Sala pod zegarem"** (`sala_pod_zegarem`) - liceum, 2003, tajemnica anonimowych wierszy. W AP: przycisk **„Tajemnica zegara”** na planszy gier. PoC kompletny (2026-11-01): 27 scen, 7 zakończeń, 8-12 minut; przetestowany w AP.
- **"Ostatnia zwrotka"** (`ostatnia_zwrotka`, 2026-11-04) - romans: willa z klubem muzycznym, nowa wokalistka Nina wyjeżdża po lecie; gracz pisze dla niej piosenkę (wybiera wersy). 23 sceny, 9 zakończeń (3 wygrane, 3 neutralne, 3 przegrane), 8-12 minut. W AP: osobny przycisk na planszy gier. Zarys: [`docs/fabula-ostatnia-zwrotka.md`](docs/fabula-ostatnia-zwrotka.md).

Repo AP: `GRA_PLAN.md` (instalacja serwera, testy).

- Kontekst, zasady, kolejka prac i mapa wszystkich repozytoriów: repo `ablelab-plany` (obok tego repo; `README.md` - kontekst, zasady, kolejka prac)
- Założenia (fabularne i techniczne): [`docs/zalozenia.md`](docs/zalozenia.md)
- Zarys fabuły: [`docs/fabula.md`](docs/fabula.md)
- Format scenariusza: [`docs/format.md`](docs/format.md)
- HTTP API: [`docs/api.md`](docs/api.md)
- Tworzenie gier przez użytkownika AP z pomocą AI: [`docs/kreator-gier.md`](docs/kreator-gier.md)
- Kompan, rozmowa z AI w AP (projekt): [`docs/kompan.md`](docs/kompan.md)
- Jak podejrzeć, co się dzieje (logi, tworzenie gry, rozgrywki, koszty): [`docs/podglad.md`](docs/podglad.md)
- Propozycja na później (odłożona): przygodówka z grafiką - [`docs/propozycja-przygodowka-graficzna.md`](docs/propozycja-przygodowka-graficzna.md)

## Struktura

```
engine/              silnik (Python 3, bez UI): scenario.py - format, game.py - gra, check.py - sprawdzanie,
                     voice.py - głos narratora i nazwy nagrań, log.py - logi (rozmowy z AI, rozgrywki)
tools/nagraj.py      nagrania Piperem (przy budowaniu obrazu Docker; Narrator - z kodu, w działającym kontenerze)
tools/statystyki.py  podsumowanie rozgrywek z logów dane/rozgrywki/ (ile gier, które zakończenia i kiedy)
tools/stan.py        alarm: stan komputera z AP dla healthchecks.io co 5 min, pauza przy wyłączaniu (poza Dockerem; tools/systemd/README.md)
api/                 HTTP API (FastAPI) - cienka warstwa nad silnikiem, bez sesji
kreator/             kreator gier z AI (osobna usługa ap-gra-kreator, port 8767): ai.py - jedyne wywołanie AI
                     z logiem, limity.py - ile gier; tworzenie.py - gra z pomysłu (pomysł z Kompana, umiejętność Gry)
                     (zarys, scenariusz, kontrola, animacja, nagrania, publikacja); prompty/ - polecenia dla AI
rysownik/            animacje gier z kreatora: usługa ap-gra-rysownik (bez sieci) uruchamia kod rysujący od AI
                     i robi klatki; zapasowy.py - nasz obrazek, gdy animacja się nie uda
scenariusz/          scenariusze (*.md)
play.py              granie w terminalu - do pisania i testowania fabuły
tests/               testy silnika i API
docs/                założenia, fabuła, format, API
Dockerfile, docker-compose.yml   kontener na komputer z AP (port 8766, obok huba IoT)
```

Dalej (`docs/zalozenia.md` → "Technologia"): front w AP (moduł z planszą i skanowaniem), później front w przeglądarce.

## Użycie

Serwer i testy działają w kontenerze (Python 3.12, wersje pakietów z `requirements*.txt`) - na komputerze potrzebny tylko Docker. `play.py` i sprawdzanie scenariusza - zwykły Python 3, bez pakietów.

```bash
docker build --target test .                           # testy w kontenerze; build przerywa się przy błędzie
docker compose up -d --build                           # serwer gry: localhost:8766, start z systemem; dokumentacja: localhost:8766/docs
docker compose down                                    # zatrzymanie
python play.py scenariusz/sala_pod_zegarem.md          # zagraj w terminalu (numer opcji; r - od nowa, q - koniec)
python -m engine.check scenariusz/sala_pod_zegarem.md  # sprawdź scenariusz
```

## Aktualizacja na komputerze z AP

Przy starcie komputera aktualizacja przebudowuje obraz i ma na to ograniczony czas (180 s). Zmiana samego kodu buduje się w kilka sekund, bo biblioteki są w warstwach z pamięci podręcznej. Obraz bazowy jest przypięty po digeście (`FROM python:3.12-slim@sha256:…` w `Dockerfile`, pilnuje tego `tests/test_dockerfile.py`), więc odświeżenie `python:3.12-slim` w Docker Hub tego nie psuje.

**Przed scaleniem zmiany, która unieważnia warstwy z bibliotekami**, przebuduj obraz na komputerze z AP przez SSH (`docker compose build` w gałęzi ze zmianą), żeby start zmieścił się w limicie. Dotyczy to:
- zmiany obrazu bazowego (nowy digest - świadome podbicie, opis w `Dockerfile`),
- zmian w `Dockerfile` w warstwach przed kodem,
- zmian w `requirements*.txt`,
- nowej gry wbudowanej (nowe nagrania lektora w obrazie).
