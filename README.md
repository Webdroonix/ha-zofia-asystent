# 🎙️ Zofia – asystent głosowy na komputer (Windows + Home Assistant + Claude) · beta


Powiedz **„Zofia”**, poczekaj na krótki dźwięk i mów. Zofia steruje **komputerem**, **domem** (Home Assistant)
i odpowiada na pytania przez **AI** (asystent HA – np. Claude przez OmniRoute albo Gemini). Odpowiada głosem Zofii.

| Powiedz | Co się stanie |
|---|---|
| „Zofia… otwórz Spotify / Discord / kalkulator” | uruchamia aplikację (szuka w menu Start) |
| „zamknij Chrome” | zamyka program |
| „głośniej”, „ciszej”, „głośność na 30”, „wycisz” | głośność Windows |
| „pauza”, „następna piosenka”, „poprzednia” | sterowanie muzyką / filmem |
| „wyszukaj w Google przepis na pierogi”, „otwórz YouTube lofi”, „otwórz stronę onet kropka pl” | przeglądarka |
| „napisz dzień dobry wszystkim” | wpisuje tekst w aktywnym oknie |
| „zrób zrzut ekranu”, „pokaż pulpit”, „zablokuj komputer” | Windows |
| „wyłącz komputer za 30 minut”, „anuluj wyłączanie”, „uśpij komputer”, „zrestartuj komputer” | zasilanie |
| „zapal światło w pokoju”, „ile stopni na dworze”, „włącz tryb nauki”, „gdzie jest mój laptop” | Home Assistant |
| dowolne pytanie („ile waży słoń?”, „pomóż mi z zadaniem…”) | AI w Home Assistancie, z pamięcią rozmowy (5 min) |
| „zapytaj Claude …” | Claude Code na tym komputerze (`claude -p`), jeśli jest zainstalowany |

Gdy Zofia zada pytanie, możesz odpowiedzieć **bez mówienia „Zofia”** (tryb rozmowy).

## Jak to działa
- **słowo budzące** – lokalnie, offline: [Vosk](https://alphacephei.com/vosk/) z polskim modelem (ok. 50 MB, pobiera się sam),
- **mowa → tekst, odpowiedź, głos** – Home Assistant [Assist](https://www.home-assistant.io/voice_control/) (pipeline z dowolnym STT, agentem rozmowy i TTS, np. Edge TTS „Zofia”),
- **komputer** – polecenia wykonuje sam program (menu Start, klawisze multimedialne, `shutdown`, przeglądarka).

## Najprościej: Zofia.exe (Windows 10/11)
1. Pobierz **Zofia.exe** z [Releases](https://github.com/Webdroonix/ha-zofia-asystent/releases/latest) – bez instalowania Pythona.
2. Uruchom. Windows może pokazać SmartScreen (program bez podpisu) → *Więcej informacji* → *Uruchom mimo to*.
3. W oknie wpisz adres Home Assistanta i token (przycisk **„Token – jak?”**), **wybierz mikrofon**, kliknij **„Zapisz i uruchom”**.
4. Pasek pokazuje poziom mikrofonu, a pole **„Słyszę”** – co rozpoznaje. Powiedz: **„Zofia!”**

W oknie ustawisz też słowa budzące, czułość na mowę, pauzę kończącą polecenie, tryb rozmowy i uruchamianie z Windows.
Ustawienia i model mowy są w `%APPDATA%\Zofia`.

## Instalacja ze źródeł (Python)
1. Zainstaluj **Python 3.10+** z python.org (zaznacz *Add python.exe to PATH*).
2. Pobierz to repozytorium (*Code → Download ZIP*) i rozpakuj np. do `C:\Zofia`.
3. W Home Assistancie: profil → **Bezpieczeństwo → Tokeny długoterminowe → Utwórz** (nazwa „Zofia”).
4. Uruchom **`Instaluj.bat`** – zainstaluje biblioteki, zapyta o adres HA i token, pobierze model mowy i (jeśli chcesz) doda Zofię do autostartu.
5. Uruchom **`Zofia.bat`** i powiedz: **„Zofia!”**

Ustawienia są w `config.json`: `pipeline` (id asystenta z HA), `slowa_budzace`, `aplikacje` (własne skróty: nazwa → polecenie), `czulosc_ciszy`, `rozmowa`, `claude_cli`.

🔒 Token HA zostaje tylko w `config.json` na Twoim komputerze. Słowo budzące działa offline – do HA wysyłane jest tylko nagranie po słowie „Zofia”.

## Licencja
MIT · autor: [Webdroonix](https://webdroonix.netlify.app/)
