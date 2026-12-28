# Alarm: stan komputera z AP

Skrypt `tools/stan.py` co 5 minut sprawdza usługi (gry 8766, kreator 8767, Kompan 8768), czy działa AP i czy jest miejsce na dysku, i mówi healthchecks.io „działa” albo „pada: kompan: timeout”. Kompan, który odpowiada, ale od 30 min nie może sprawdzić poczty albo AI nie ma środków (zły klucz), też daje alarm. Przy normalnym wyłączaniu komputera alarm jest wstrzymany (pauza), więc wyłączony komputer nie daje maila. **Na baterii** (laptop bez zasilacza) po każdym „działa” alarm też jest wstrzymany: laptop na baterii sam zasypia po chwili bezczynności albo się rozładowuje, a to nie awaria. Pierwszy sygnał po wybudzeniu albo po podłączeniu zasilacza wznawia alarm. Awarie usług („pada: …”) dają alarm także na baterii (od 2026-12-28). Na zewnątrz idą tylko nazwy usług i krótki powód, nigdy odpowiedzi usług. Zgłoszenie: ablelab-plany #105.

## Instalacja (raz na komputer, `<użytkownik>` - konto, w którego katalogu domowym jest `ap-gra`)

1. W healthchecks.io: osobny check dla tego komputera (nazwa jak w Tailscale), okres 5 min, czas łaski 10-15 min; klucz API projektu (do pauzy).
2. Plik `~/.ablelab/stan.conf` (opis pól na początku `tools/stan.py`), `chmod 600`:
   ```
   [healthchecks]
   ping_url = https://hc-ping.com/<uuid>
   api_key = <klucz API>
   ```
3. Próba bez wysyłania: `python3 ~/ap-gra/tools/stan.py --dry-run`
4. Jednostki (sudo):
   ```
   sudo cp ~/ap-gra/tools/systemd/ablelab-stan* /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now ablelab-stan@<użytkownik>.timer ablelab-stan-pauza@<użytkownik>.service
   ```
5. Sprawdzenie: `systemctl list-timers ablelab-stan*`, `journalctl -u ablelab-stan@<użytkownik>.service -n 20`.

Tuż po starcie systemu (domyślnie 10 min) błędy nie są zgłaszane - usługi i AP dopiero się uruchamiają.
