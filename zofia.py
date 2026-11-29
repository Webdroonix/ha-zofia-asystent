# -*- coding: utf-8 -*-
"""
Zofia – asystent głosowy na komputer z Windowsem (beta)
https://github.com/Webdroonix/ha-zofia-asystent  (MIT)

Powiedz „Zofia” (albo „hej Zofia”), poczekaj na dźwięk i wydaj polecenie:
  • komputer:  „otwórz Spotify”, „zamknij Chrome”, „głośniej”, „wycisz”, „pauza”, „następna piosenka”,
               „wyszukaj w Google przepis na pierogi”, „otwórz YouTube lofi”, „zablokuj komputer”,
               „wyłącz komputer za 30 minut”, „zrób zrzut ekranu”, „napisz dzień dobry”, „pokaż pulpit”
  • dom (HA):  „zapal światło w pokoju”, „ile jest stopni na dworze”, „włącz tryb nauki”
  • Claude:    każde inne pytanie trafia do asystenta Home Assistanta (Claude przez OmniRoute);
               „zapytaj Claude …” – jeśli na komputerze jest zainstalowany Claude Code (polecenie `claude`)

Słowo budzące rozpoznaje lokalnie Vosk (polski model, offline). Mowę na tekst, odpowiedzi i głos
(Zofia) robi Home Assistant (Assist pipeline). Token HA zostaje tylko w pliku config.json na tym komputerze.
"""
import ctypes
import difflib
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from collections import deque

WERSJA = "0.2.4-beta"
KATALOG = (os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Zofia") if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
os.makedirs(KATALOG, exist_ok=True)
PLIK_CFG = os.path.join(KATALOG, "config.json")
PLIK_LOG = os.path.join(KATALOG, "zofia.log")
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-pl-0.22.zip"
MODEL_DIR = os.path.join(KATALOG, "vosk-model-small-pl-0.22")
RATE = 16000

DOMYSLNE = {
    "ha_url": "http://192.168.1.25:8123",
    "token": "",
    "pipeline": "01m8mgxz8yefw7e3yhhhhawcak",
    "slowa_budzace": ["zofia", "hej zofia", "zosia"],
    "czulosc_ciszy": 1.0,          # sekundy ciszy kończące polecenie
    "max_polecenie": 9,            # maks. długość polecenia w sekundach
    "dzwiek": True,
    "rozmowa": True,               # po pytaniu Zofii słucha odpowiedzi bez słowa budzącego
    "claude_cli": True,            # „zapytaj Claude …” → polecenie `claude -p` (Claude Code)
    "persona": "Jesteś Zofią – asystentką głosową na komputerze Krzysztofa. Mów o sobie w rodzaju żeńskim (np. włączyłam, zrobiłam), krótko i naturalnie, bez list.",
    "mikrofon": None,              # nazwa urządzenia wejściowego (None = domyślny Windows)
    "prog_glosu": 2.6,             # ile razy głośniej niż szum = mowa
    "aplikacje": {                 # własne skróty: nazwa mówiona → polecenie / ścieżka
        "przeglądarka": "__www__",
        "przeglądarkę": "__www__",
        "internet": "__www__",
        "notatnik": "notepad",
        "kalkulator": "calc",
        "pliki": "explorer",
        "eksplorator": "explorer",
        "menedżer zadań": "taskmgr",
        "ustawienia": "start ms-settings:",
        "terminal": "wt",
        "paint": "mspaint",
    },
}


# ------------------------------------------------------------------ pomocnicze
UI = None   # okno (zofia_gui) podpina tu obiekt z metodami: log, status, slysze, poziom


def log(*a):
    t = time.strftime("%H:%M:%S") + " " + " ".join(str(x) for x in a)
    if UI:
        try:
            UI.log(t)
        except Exception:
            pass
    try:
        print(t, flush=True)
    except Exception:
        pass
    try:
        with open(PLIK_LOG, "a", encoding="utf-8") as f:
            f.write(t + "\n")
    except Exception:
        pass


def bez_ogonkow(s):
    s = s.lower().replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def wczytaj_cfg():
    cfg = dict(DOMYSLNE)
    if os.path.exists(PLIK_CFG):
        with open(PLIK_CFG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def zapisz_cfg(cfg):
    with open(PLIK_CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ------------------------------------------------------------------ dźwięk (bez dodatkowych bibliotek)
def odtworz(plik):
    """MP3/WAV przez Windows MCI – czeka do końca."""
    mci = ctypes.windll.winmm.mciSendStringW
    alias = "zofia%d" % int(time.time() * 1000)
    mci('open "%s" type mpegvideo alias %s' % (plik, alias), None, 0, 0)
    mci("play %s wait" % alias, None, 0, 0)
    mci("close %s" % alias, None, 0, 0)


def pik(wysoki=True):
    try:
        import winsound
        winsound.Beep(880 if wysoki else 520, 90)
        if wysoki:
            winsound.Beep(1175, 70)
    except Exception:
        pass


# ------------------------------------------------------------------ Home Assistant (Assist pipeline)
class HA:
    def __init__(self, cfg):
        self.cfg = cfg
        self.url = cfg["ha_url"].rstrip("/")
        self.conv_id = None
        self.conv_czas = 0

    def _ws(self):
        from websockets.sync.client import connect
        ws_url = self.url.replace("http", "ws", 1) + "/api/websocket"
        ws = connect(ws_url, max_size=None, open_timeout=10)
        json.loads(ws.recv())
        ws.send(json.dumps({"type": "auth", "access_token": self.cfg["token"]}))
        r = json.loads(ws.recv())
        if r.get("type") != "auth_ok":
            raise RuntimeError("Zły token Home Assistanta – popraw config.json")
        return ws

    def stt(self, audio_bytes):
        """Mowa → tekst (STT z pipeline'u HA)."""
        ws = self._ws()
        try:
            ws.send(json.dumps({"id": 1, "type": "assist_pipeline/run", "start_stage": "stt", "end_stage": "stt",
                                "input": {"sample_rate": RATE}, "pipeline": self.cfg["pipeline"]}))
            handler = None
            tekst = ""
            while True:
                m = json.loads(ws.recv(timeout=60))
                if m.get("type") == "result" and not m.get("success"):
                    raise RuntimeError(m.get("error"))
                if m.get("type") != "event":
                    continue
                e = m["event"]
                if e["type"] == "run-start":
                    handler = e["data"]["runner_data"]["stt_binary_handler_id"]
                    for i in range(0, len(audio_bytes), 4096):
                        ws.send(bytes([handler]) + audio_bytes[i:i + 4096])
                    ws.send(bytes([handler]))
                elif e["type"] == "stt-end":
                    tekst = (e["data"].get("stt_output") or {}).get("text", "")
                elif e["type"] == "error":
                    log("Błąd rozpoznawania mowy w HA:", e["data"].get("message") or e["data"])
                    break
                elif e["type"] == "run-end":
                    break
            return tekst.strip()
        finally:
            ws.close()

    def zapytaj(self, tekst):
        """Tekst → odpowiedź asystenta (Claude/HA) + adres nagrania głosu."""
        if time.time() - self.conv_czas > 300:
            self.conv_id = None
        if not self.conv_id and self.cfg.get("persona"):
            tekst = "[" + self.cfg["persona"] + "] " + tekst
        msg = {"id": 1, "type": "assist_pipeline/run", "start_stage": "intent", "end_stage": "tts",
               "input": {"text": tekst}, "pipeline": self.cfg["pipeline"]}
        if self.conv_id:
            msg["conversation_id"] = self.conv_id
        return self._run(msg)

    def powiedz_tekst(self, tekst):
        return self._run({"id": 1, "type": "assist_pipeline/run", "start_stage": "tts", "end_stage": "tts",
                          "input": {"text": tekst}, "pipeline": self.cfg["pipeline"]})

    def _run(self, msg):
        ws = self._ws()
        odp, url, pytanie = "", None, False
        try:
            ws.send(json.dumps(msg))
            while True:
                m = json.loads(ws.recv(timeout=120))
                if m.get("type") == "result" and not m.get("success"):
                    raise RuntimeError(m.get("error"))
                if m.get("type") != "event":
                    continue
                e = m["event"]
                d = e.get("data") or {}
                if e["type"] == "intent-end":
                    io = d.get("intent_output") or {}
                    odp = (((io.get("response") or {}).get("speech") or {}).get("plain") or {}).get("speech", "")
                    pytanie = bool(io.get("continue_conversation"))
                    if io.get("conversation_id"):
                        self.conv_id, self.conv_czas = io["conversation_id"], time.time()
                elif e["type"] == "tts-end":
                    url = (d.get("tts_output") or {}).get("url")
                elif e["type"] == "error":
                    log("HA błąd:", d)
                    break
                elif e["type"] == "run-end":
                    break
        finally:
            ws.close()
        return odp, url, pytanie

    def graj(self, url):
        if not url:
            log("Brak nagrania odpowiedzi z HA (sprawdź TTS w asystencie).")
            return
        if url.startswith("/"):
            url = self.url + url
        plik = os.path.join(tempfile.gettempdir(), "zofia_odp" + (".wav" if url.endswith(".wav") else ".mp3"))
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.cfg["token"]})
        with urllib.request.urlopen(req, timeout=30) as r, open(plik, "wb") as f:
            f.write(r.read())
        try:
            odtworz(plik)
        except Exception as e:
            log("Nie mogę odtworzyć odpowiedzi:", e)


# ------------------------------------------------------------------ sterowanie komputerem
VK = {"vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD, "next": 0xB0, "prev": 0xB1, "play": 0xB3, "lwin": 0x5B, "d": 0x44,
      "snapshot": 0x2C}


def klawisz(*kody):
    u = ctypes.windll.user32
    for k in kody:
        u.keybd_event(k, 0, 0, 0)
    for k in reversed(kody):
        u.keybd_event(k, 0, 2, 0)


def pisz(tekst):
    """Wpisuje tekst w aktywnym oknie (Unicode, polskie znaki działają)."""
    u = ctypes.windll.user32

    class KI(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class INP(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KI), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

    for ch in tekst:
        for flag in (0x0004, 0x0004 | 0x0002):
            i = INP(type=1)
            i.ki = KI(0, ord(ch), flag, 0, None)
            u.SendInput(1, ctypes.byref(i), ctypes.sizeof(INP))


def skroty_menu_start():
    sc = {}
    for baza in (os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
                 os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs")):
        for p in glob.glob(os.path.join(baza, "**", "*.lnk"), recursive=True):
            n = os.path.splitext(os.path.basename(p))[0]
            if "uninstall" in n.lower() or "odinstaluj" in n.lower():
                continue
            sc[bez_ogonkow(n)] = p
    return sc


def aplikacje_start():
    """Wszystkie aplikacje z menu Start – także ze Sklepu Microsoft (Spotify, WhatsApp…): nazwa → AppID."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                           capture_output=True, text=True, timeout=30, encoding="utf-8", errors="ignore",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dane = json.loads(r.stdout or "[]")
        if isinstance(dane, dict):
            dane = [dane]
        return {bez_ogonkow(a["Name"]): (a["Name"], a["AppID"]) for a in dane if a.get("Name") and a.get("AppID")}
    except Exception as e:
        log("Lista aplikacji:", e)
        return {}


class Komputer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.skroty = skroty_menu_start()
        self.appki = {}
        threading.Thread(target=self._wczytaj_appki, daemon=True).start()

    def _wczytaj_appki(self):
        self.appki = aplikacje_start()
        log("Znam %d aplikacji z menu Start." % (len(self.appki) or len(self.skroty)))

    def _znajdz_aplikacje(self, nazwa):
        n = bez_ogonkow(nazwa).strip(" .")
        for k, v in self.cfg.get("aplikacje", {}).items():
            if bez_ogonkow(k) == n:
                return ("cmd", v, k)
        if n in self.skroty:
            return ("lnk", self.skroty[n], nazwa)
        for k, p in self.skroty.items():                                   # „spotify” ⊂ „spotify music”
            if n and (k.startswith(n) or n in k.split()):
                return ("lnk", p, os.path.splitext(os.path.basename(p))[0])
        if n in self.appki:
            return ("app", self.appki[n][1], self.appki[n][0])
        for k, (nazwa, appid) in self.appki.items():
            if n and (k.startswith(n) or n in k.split()):
                return ("app", appid, nazwa)
        best = difflib.get_close_matches(n, list(self.skroty) + list(self.appki), n=1, cutoff=0.7)
        if best:
            if best[0] in self.skroty:
                p = self.skroty[best[0]]
                return ("lnk", p, os.path.splitext(os.path.basename(p))[0])
            nazwa, appid = self.appki[best[0]]
            return ("app", appid, nazwa)
        return None

    def wykonaj(self, tekst):
        """Zwraca (zdanie do powiedzenia) albo None, gdy to nie polecenie dla komputera."""
        t = tekst.strip().rstrip(".!?")
        n = bez_ogonkow(t)

        # głośność / wyciszenie (także gdy STT usłyszy „cisz mi dźwięk”)
        if re.search(r"\b(wycisz|cisz|wylacz (dzwiek|glos)|mute)\w*", n) and not re.search(r"\b(swiatl|lamp|telewizor|radio|nest)", n):
            klawisz(VK["mute"])
            return ""
        if re.search(r"\b(scisz|przycisz|ciszej)", n) and not re.search(r"\b(telewizor|radio|nest)", n):
            for _ in range(5):
                klawisz(VK["vol_down"])
            return ""
        if re.search(r"\b(glosniej|podglos)", n) and not re.search(r"\b(telewizor|radio|nest)", n):
            for _ in range(5):
                klawisz(VK["vol_up"])
            return ""

        na_pc = bool(re.search(r"\bna (moim |tym )?(komputerze|kompie|laptopie|pc|pecie)\b", n))
        m = re.match(r"^(otworz|uruchom|wlacz|odpal|odpar|odpalaj|wystartuj|zapusc|wejdz w)\s+(.+)$", n)
        if m and (na_pc or not re.search(r"\b(swiatl|lamp|tryb|telewizor|radio|odkurzacz|grazyn|piec|ogrzewan)", n)):
            cel = t.split(None, 1)[1]
            cel = re.sub(r"(?i)\bna (moim |tym )?(komputerze|kompie|laptopie|pc|pecie)\b", " ", cel)
            cel = re.sub(r"(?i)\b(mi|aplikacj[eęai]|aplikacja|apk[eęa]|program(u)?|gr[eęy]|stron[eęy] internetow[aą])\b", " ", cel)
            cel = re.sub(r"\s+", " ", cel).strip(" .,")
            cel_n = bez_ogonkow(cel)
            mm = re.match(r"^(youtube|yt)\s*(.*)$", cel_n)
            if mm:
                q = cel.split(None, 1)[1] if mm.group(2) else ""
                webbrowser.open("https://www.youtube.com/" + ("results?search_query=" + urllib.parse.quote(q) if q else ""))
                return "Otwieram YouTube" + (", szukam: " + q if q else "") + "."
            mm = re.match(r"^strone?\s+(.+)$", cel_n)
            if mm or re.match(r"^[a-z0-9\-]+(\s*kropka\s*|\.)(pl|com|eu|org|net|io|dev)$", cel_n):
                adres = (mm.group(1) if mm else cel_n).replace(" kropka ", ".").replace("kropka", ".").replace(" ", "")
                webbrowser.open("https://" + adres)
                return "Otwieram " + adres + "."
            app = self._znajdz_aplikacje(cel)
            if app:
                rodzaj, sciezka, nazwa = app
                log("Uruchamiam:", nazwa)
                if rodzaj == "lnk":
                    os.startfile(sciezka)
                elif rodzaj == "app":
                    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + sciezka])
                elif sciezka == "__www__":
                    webbrowser.open("https://www.google.com")
                else:
                    subprocess.Popen(sciezka, shell=True)
                return "Otwieram " + nazwa + "."
            if na_pc or n.startswith(("otworz", "uruchom", "odpal", "odpar", "wystartuj", "zapusc")):
                return "Nie znalazłam na komputerze programu " + cel + "."
            return None   # „włącz …” bez pasującego programu – może to coś w domu

        m = re.match(r"^(zamknij|wylacz)\s+(.+)$", n)
        if m and not re.search(r"\b(komputer|kompa|swiatl|lamp|tryb|telewizor|radio|odkurzacz|grazyn|piec|dzwiek|muzyk|glos)", n):
            nazwa = m.group(2).strip()
            proc = {"chrome": "chrome.exe", "przegladarke": "chrome.exe", "spotify": "Spotify.exe", "discord": "Discord.exe",
                    "steam": "steam.exe", "notatnik": "notepad.exe", "edge": "msedge.exe", "firefox": "firefox.exe",
                    "teams": "ms-teams.exe", "word": "WINWORD.EXE", "excel": "EXCEL.EXE"}.get(nazwa)
            if not proc:
                lista = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, errors="ignore").stdout
                nazwy = sorted({l.split('","')[0].strip('"') for l in lista.splitlines() if l})
                trafione = [p for p in nazwy if bez_ogonkow(p).startswith(nazwa.replace(" ", ""))]
                proc = trafione[0] if trafione else None
            if proc:
                subprocess.run(["taskkill", "/IM", proc], capture_output=True)
                return "Zamykam " + nazwa + "."
            return None

        if re.search(r"\b(glosniej|podglos)", n):
            for _ in range(5):
                klawisz(VK["vol_up"])
            return ""
        if re.search(r"\b(ciszej|przycisz)", n):
            for _ in range(5):
                klawisz(VK["vol_down"])
            return ""
        m = re.search(r"glosnosc\w*\s+(na\s+)?(\d{1,3})", n)
        if m:
            cel = max(0, min(100, int(m.group(2))))
            for _ in range(50):
                klawisz(VK["vol_down"])
            for _ in range(cel // 2):
                klawisz(VK["vol_up"])
            return "Głośność %d procent." % cel
        if re.fullmatch(r"(wycisz|wycisz komputer|wylacz dzwiek|wlacz dzwiek)", n):
            klawisz(VK["mute"])
            return ""
        if re.fullmatch(r"(pauza|zatrzymaj|stop|wznow|graj dalej|pusc dalej)( muzyke)?", n):
            klawisz(VK["play"])
            return ""
        if re.search(r"\b(nastepn\w+|dalej)\b.*\b(piosenk|utwor|kawalek)|^nastepn\w*$|^dalej$", n):
            klawisz(VK["next"])
            return ""
        if re.search(r"\b(poprzedni\w*)\b", n):
            klawisz(VK["prev"])
            return ""

        m = re.match(r"^(wyszukaj|znajdz|poszukaj|wygoogluj)( w google| w internecie)?\s+(.+)$", n)
        if m:
            q = t.split(None, 1)[1]
            q = re.sub(r"(?i)^(w google|w internecie)\s+", "", q)
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(q))
            return "Szukam: " + q + "."

        if re.search(r"zablokuj (komputer|ekran|kompa)", n):
            ctypes.windll.user32.LockWorkStation()
            return "Blokuję komputer."
        if re.search(r"pokaz pulpit", n):
            klawisz(VK["lwin"], VK["d"])
            return ""
        if re.search(r"zrzut ekranu|screen", n):
            klawisz(VK["lwin"], VK["snapshot"])
            return "Zrobione, zrzut jest w folderze Obrazy, Zrzuty ekranu."
        m = re.match(r"^(napisz|wpisz|podyktuj)\s+(.+)$", n)
        if m:
            pisz(t.split(None, 1)[1])
            return ""
        m = re.search(r"(wylacz|zamknij) (komputer|kompa)( za (\d+) minut\w*)?", n)
        if m:
            minuty = int(m.group(4)) if m.group(4) else 1
            subprocess.run(["shutdown", "/s", "/t", str(minuty * 60)])
            return "Wyłączę komputer za %d minut%s. Powiedz: anuluj wyłączanie, jeśli zmienisz zdanie." % (minuty, "ę" if minuty == 1 else "")
        if re.search(r"(anuluj|przerwij) (wylaczanie|wylaczenie|restart)", n):
            subprocess.run(["shutdown", "/a"])
            return "Anulowane."
        if re.search(r"(zrestartuj|uruchom ponownie) (komputer|kompa)", n):
            subprocess.run(["shutdown", "/r", "/t", "60"])
            return "Restart za minutę."
        if re.search(r"(uspij|uśpij) (komputer|kompa)", n):
            subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)
            return "Usypiam komputer."
        return None


def zapytaj_claude_cli(pytanie):
    exe = shutil.which("claude")
    if not exe:
        return None
    prompt = "Odpowiedz po polsku, krótko (najwyżej trzy zdania, bez list i bez kodu), bo odpowiedź zostanie przeczytana na głos: " + pytanie
    try:
        r = subprocess.run([exe, "-p", prompt], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="ignore")
        return (r.stdout or "").strip()[:800] or None
    except Exception as e:
        log("claude CLI:", e)
        return None


# ------------------------------------------------------------------ nasłuch
class Stop(Exception):
    pass


def lista_mikrofonow():
    import sounddevice as sd
    out, widziane = [], set()
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            api = sd.query_hostapis(d["hostapi"])["name"]
            if "WDM-KS" in api:
                continue
            nazwa = d["name"]
            if nazwa in widziane:
                continue
            widziane.add(nazwa)
            out.append((i, nazwa))
    return out


class Ucho:
    def __init__(self, cfg, stop=None):
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        self.cfg = cfg
        self.stop = stop or threading.Event()
        self.q = queue.Queue()
        self.bufor = deque(maxlen=30)        # ostatnie ~3 s dźwięku (z imieniem i początkiem polecenia)
        self.model = Model(MODEL_DIR)
        # bez ograniczonej gramatyki – imię „Zofia” może nie być w słowniku małego modelu,
        # więc rozpoznajemy swobodnie i szukamy podobnych słów (zofia, zosia, sofia, zofii…)
        self.slowa = [bez_ogonkow(w) for w in cfg["slowa_budzace"]] + ["zofi", "zosi", "sofi", "zofja", "sophia"]
        self.rec = KaldiRecognizer(self.model, RATE)
        dev = None
        if cfg.get("mikrofon"):
            for i, n in lista_mikrofonow():
                if n == cfg["mikrofon"]:
                    dev = i
                    break
        self.stream = sd.RawInputStream(samplerate=RATE, blocksize=1600, dtype="int16", channels=1, device=dev,
                                        callback=self._cb)
        self.stream.start()
        log("Mikrofon:", sd.query_devices(dev if dev is not None else sd.default.device[0])["name"])
        self.szum = self._kalibruj()

    def _cb(self, d, f, t, s):
        b = bytes(d)
        self.q.put(b)
        if UI:
            try:
                UI.poziom(min(1.0, self._rms(b) / 4000.0))
            except Exception:
                pass

    def lokalnie(self, audio):
        """Zapasowe rozpoznanie mowy (Vosk, offline), gdy STT w HA zawiedzie."""
        from vosk import KaldiRecognizer
        r = KaldiRecognizer(self.model, RATE)
        r.AcceptWaveform(audio)
        return json.loads(r.FinalResult()).get("text", "").strip()

    def zamknij(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass

    def _get(self):
        while True:
            if self.stop.is_set():
                raise Stop()
            try:
                return self.q.get(timeout=0.3)
            except queue.Empty:
                continue

    @staticmethod
    def _rms(b):
        import array
        a = array.array("h", b)
        return (sum(x * x for x in a) / max(1, len(a))) ** 0.5

    def _kalibruj(self):
        probki = [self._rms(self._get()) for _ in range(15)]
        szum = sorted(probki)[len(probki) // 2]
        log("Poziom szumu: %d" % szum)
        if szum > 700:
            log("Głośno w tle (albo ktoś mówił przy starcie) – biorę niższy próg.")
            szum = 450
        return max(150, szum)

    def wyczysc(self):
        while not self.q.empty():
            self.q.get_nowait()

    def czekaj_na_slowo(self):
        self.wyczysc()
        self.rec.Reset()
        self.bufor.clear()
        ostatni = ""
        while True:
            d = self._get()
            self.bufor.append(d)
            if self.rec.AcceptWaveform(d):
                txt = bez_ogonkow(json.loads(self.rec.Result()).get("text", ""))
            else:
                txt = bez_ogonkow(json.loads(self.rec.PartialResult()).get("partial", ""))
            if txt and txt != ostatni:
                ostatni = txt
                if UI:
                    UI.slysze(txt[-80:])
                else:
                    print("\r  słyszę: " + txt[-70:].ljust(70), end="", flush=True)
            if txt and any(w in txt for w in self.slowa):
                if not UI:
                    print()
                log("Wykryto słowo budzące:", txt)
                self.rec.Reset()
                return

    def nagraj(self, czekaj_start=4.0, z_bufora=False):
        """Nagrywa polecenie do chwili ciszy. Zwraca bajty PCM 16 kHz albo b''.
        z_bufora=True: dokleja ostatnie ~3 s (imię + początek polecenia) i od razu liczy ciszę,
        więc „Zofia, otwórz kalkulator” jednym ciągiem też działa."""
        if z_bufora:
            audio, mowi = bytearray(b"".join(self.bufor)), True
        else:
            self.wyczysc()
            audio, mowi = bytearray(), False
        cisza, start = 0.0, time.time()
        prog = self.szum * float(self.cfg.get("prog_glosu", 2.6))
        while True:
            d = self._get()
            audio += d
            glos = self._rms(d) > prog
            dt = len(d) / 2 / RATE
            if glos:
                mowi, cisza = True, 0.0
            elif mowi:
                cisza += dt
            if mowi and cisza >= float(self.cfg["czulosc_ciszy"]):
                break
            if not mowi and time.time() - start > czekaj_start:
                log("Nie usłyszałam polecenia (za cicho?) – zwiększ „Czułość na mowę” w oknie.")
                return b""
            if time.time() - start > float(self.cfg["max_polecenie"]):
                break
        return bytes(audio)


# ------------------------------------------------------------------ główna pętla
def obsluz(tekst, ha, pc, cfg):
    log("Ty:", tekst)
    n = bez_ogonkow(tekst)
    if cfg.get("claude_cli") and re.match(r"^(zapytaj )?(claude|klaudiusz|klod)\w*[ ,]", n):
        pytanie = re.sub(r"(?i)^(zapytaj\s+)?\S+[\s,]+", "", tekst)
        odp = zapytaj_claude_cli(pytanie)
        if odp:
            log("Claude:", odp)
            _, url, _ = ha.powiedz_tekst(odp)
            ha.graj(url)
            return False
    try:
        zdanie = pc.wykonaj(tekst)
    except Exception as e:
        log("Komputer – błąd:", e)
        zdanie = None
    if zdanie is not None:
        if zdanie:
            _, url, _ = ha.powiedz_tekst(zdanie)
            ha.graj(url)
        else:
            pik(False)
        return False
    odp, url, pytanie = ha.zapytaj(tekst)
    log("Zofia:", odp)
    ha.graj(url)
    return pytanie or odp.strip().endswith("?")


def setup():
    cfg = wczytaj_cfg()
    print("=== Zofia – konfiguracja ===")
    adres = input("Adres Home Assistanta [%s]: " % cfg["ha_url"]).strip()
    if adres:
        cfg["ha_url"] = adres
    print("Token: w HA kliknij swój profil (lewy dół) → Bezpieczeństwo → Tokeny długoterminowe → Utwórz (nazwa: Zofia).")
    tok = input("Wklej token (zostanie tylko w config.json na tym komputerze): ").strip()
    if tok:
        cfg["token"] = tok
    zapisz_cfg(cfg)
    pobierz_model()
    if input("Uruchamiać Zofię razem z Windowsem? [T/n]: ").strip().lower() not in ("n", "nie"):
        autostart()
    print("Gotowe. Uruchom Zofia.bat i powiedz: Zofia!")


def pobierz_model():
    if os.path.isdir(MODEL_DIR):
        return
    log("Pobieram polski model rozpoznawania mowy (ok. 50 MB)…")
    zipp = os.path.join(KATALOG, "model.zip")
    urllib.request.urlretrieve(MODEL_URL, zipp)
    with zipfile.ZipFile(zipp) as z:
        z.extractall(KATALOG)
    os.remove(zipp)


def autostart():
    startup = os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs\Startup\Zofia.lnk")
    if getattr(sys, "frozen", False):
        cel, arg = sys.executable, "--start --ukryj"
    else:
        cel = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        arg = '"%s"' % os.path.abspath(__file__)
    ps = ('$s=(New-Object -ComObject WScript.Shell).CreateShortcut("%s");$s.TargetPath="%s";'
          "$s.Arguments='%s';$s.WorkingDirectory=\"%s\";$s.Save()") % (startup, cel, arg, KATALOG)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
    log("Dodano do autostartu:", startup)


def usun_autostart():
    p = os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs\Startup\Zofia.lnk")
    if os.path.exists(p):
        os.remove(p)


def jest_autostart():
    return os.path.exists(os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs\Startup\Zofia.lnk"))


def utnij_imie(tekst, cfg):
    """„Zofia, otwórz kalkulator” → „otwórz kalkulator”."""
    t = (tekst or "").strip()
    log("Rozpoznano:", t or "(nic)")
    slowa = "|".join(re.escape(w) for w in cfg["slowa_budzace"]) + r"|zofi\w*|zosi\w*|sofi\w*|zofj\w*"
    t = re.sub(r"(?i)^\W*(hej\W+|hey\W+)?(" + slowa + r")\b[\s,.!?:;-]*", "", t).strip()
    return t


REPO = "Webdroonix/ha-zofia-asystent"


def _wersja_krotka(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def sprawdz_aktualizacje():
    """Zwraca (tag, url_exe) gdy na GitHubie jest nowsza wersja, inaczej None."""
    try:
        req = urllib.request.Request("https://api.github.com/repos/%s/releases/latest" % REPO, headers={"User-Agent": "Zofia"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        tag = d.get("tag_name", "")
        url = next((a["browser_download_url"] for a in d.get("assets", []) if a["name"].lower() == "zofia.exe"), None)
        if url and _wersja_krotka(tag) > _wersja_krotka(WERSJA):
            return tag, url
    except Exception as e:
        log("Sprawdzanie aktualizacji:", e)
    return None


def aktualizuj(url):
    """Pobiera nowy Zofia.exe, podmienia bieżący plik i uruchamia go ponownie (tylko wersja .exe)."""
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Aktualizacja automatyczna działa w Zofia.exe (w wersji z Pythona pobierz nowe pliki z GitHuba).")
    exe = sys.executable
    nowy = exe + ".nowy"
    urllib.request.urlretrieve(url, nowy)
    bat = os.path.join(tempfile.gettempdir(), "zofia_aktualizacja.bat")
    with open(bat, "w", encoding="utf-8") as f:
        f.write('@echo off\r\nping 127.0.0.1 -n 3 >nul\r\n:p\r\nmove /y "%s" "%s" >nul 2>nul || (ping 127.0.0.1 -n 2 >nul & goto p)\r\n'
                'start "" "%s" --start\r\ndel "%%~f0"\r\n' % (nowy, exe, exe))
    subprocess.Popen(["cmd", "/c", bat], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    os._exit(0)


def status(t):
    if UI:
        try:
            UI.status(t)
        except Exception:
            pass


def petla(cfg, stop):
    """Główna pętla asystenta (używana przez konsolę i przez okno)."""
    pobierz_model()
    ha, pc = HA(cfg), Komputer(cfg)
    ha._ws().close()
    log("Połączono z Home Assistantem:", cfg["ha_url"])
    ucho = Ucho(cfg, stop)
    log("Zofia %s nasłuchuje. Powiedz: %s" % (WERSJA, " / ".join(cfg["slowa_budzace"])))
    rozmowa = False
    try:
        while not stop.is_set():
            try:
                if not rozmowa:
                    status("Nasłuchuję – powiedz „Zofia”")
                    ucho.czekaj_na_slowo()
                status("Słucham…")
                if rozmowa:
                    if cfg.get("dzwiek"):
                        pik(True)
                    audio = ucho.nagraj(czekaj_start=5.0)
                else:
                    audio = ucho.nagraj(z_bufora=True)        # imię + to, co padło zaraz po nim
                if not audio:
                    rozmowa = False
                    continue
                status("Myślę…")
                log("Nagrano %.1f s, rozpoznaję…" % (len(audio) / 2 / RATE))
                surowy = ha.stt(audio)
                if not surowy:
                    log("Ponawiam rozpoznawanie (serwer mowy bywa przeciążony)…")
                    surowy = ha.stt(audio)
                if not surowy:
                    surowy = ucho.lokalnie(audio)
                    if surowy:
                        log("Rozpoznałam lokalnie (zapas):", surowy)
                tekst = utnij_imie(surowy, cfg) if not rozmowa else surowy
                if not tekst and not rozmowa:
                    # było samo „Zofia” – teraz czekamy na polecenie
                    status("Słucham…")
                    if cfg.get("dzwiek"):
                        pik(True)
                    audio = ucho.nagraj(czekaj_start=5.0)
                    tekst = (ha.stt(audio) or ucho.lokalnie(audio)) if audio else ""
                if not tekst:
                    log("Nic nie zrozumiałam.")
                    rozmowa = False
                    pik(False)
                    continue
                status("Mówię…")
                rozmowa = obsluz(tekst, ha, pc, cfg) and cfg.get("rozmowa", True)
            except Stop:
                break
            except Exception as e:
                log("Błąd:", e)
                rozmowa = False
                time.sleep(2)
    finally:
        ucho.zamknij()
        status("Zatrzymana")


def main():
    if "--setup" in sys.argv:
        return setup()
    cfg = wczytaj_cfg()
    if not cfg.get("token"):
        print("Brak tokenu – uruchom: python zofia.py --setup  (albo program z oknem: zofia_gui.py)")
        return
    try:
        petla(cfg, threading.Event())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log("NIE MOGĘ wystartować:", e)
        input("Enter, żeby zamknąć…")


if __name__ == "__main__":
    main()
