# -*- coding: utf-8 -*-
"""Zofia – okno ustawień i podglądu (tkinter). Z tego pliku budowany jest Zofia.exe."""
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

import zofia as Z

BG, CARD, INK, MUTED, ACC, OK, ERR = "#141a22", "#1d2530", "#e6eef4", "#93a4b5", "#a78bfa", "#4ade80", "#fb7185"


class Okno:
    def __init__(self, root):
        self.root = root
        self.cfg = Z.wczytaj_cfg()
        self.q = queue.Queue()
        self.stop = None
        self.watek = None
        Z.UI = self
        root.title("Zofia %s – asystent głosowy" % Z.WERSJA)
        root.geometry("560x720")
        root.minsize(480, 600)
        root.configure(bg=BG)
        try:
            root.iconbitmap(default=Z.os.path.join(getattr(sys, "_MEIPASS", Z.KATALOG), "zofia.ico"))
        except Exception:
            pass
        st = ttk.Style()
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=INK, fieldbackground=CARD, font=("Segoe UI", 10))
        st.configure("Card.TFrame", background=CARD)
        st.configure("Card.TLabel", background=CARD, foreground=INK)
        st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        st.configure("Big.TLabel", background=BG, foreground=INK, font=("Segoe UI Semibold", 17))
        st.configure("TCheckbutton", background=CARD, foreground=INK)
        st.map("TCheckbutton", background=[("active", CARD)])
        st.configure("Acc.TButton", background=ACC, foreground="#1b1036", font=("Segoe UI Semibold", 11), padding=8, borderwidth=0)
        st.map("Acc.TButton", background=[("active", "#c4b5fd")])
        st.configure("TButton", background=CARD, foreground=INK, padding=6, borderwidth=0)
        st.map("TButton", background=[("active", "#2a3442")])
        st.configure("Level.Horizontal.TProgressbar", troughcolor=CARD, background=OK, borderwidth=0, thickness=10)
        st.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=INK, arrowcolor=INK)
        root.option_add("*TCombobox*Listbox.background", CARD)
        root.option_add("*TCombobox*Listbox.foreground", INK)

        top = ttk.Frame(root, padding=(18, 16, 18, 6))
        top.pack(fill="x")
        ttk.Label(top, text="🎙️  Zofia", style="Big.TLabel").pack(side="left")
        ttk.Label(top, text=" " + Z.WERSJA, foreground=MUTED, background=BG).pack(side="left", pady=(8, 0))
        self.l_status = ttk.Label(top, text="Zatrzymana", foreground=MUTED, background=BG, font=("Segoe UI", 11))
        self.l_status.pack(side="right")

        live = ttk.Frame(root, padding=14, style="Card.TFrame")
        live.pack(fill="x", padx=18, pady=6)
        ttk.Label(live, text="Mikrofon – poziom", style="Muted.TLabel").pack(anchor="w")
        self.bar = ttk.Progressbar(live, style="Level.Horizontal.TProgressbar", maximum=100)
        self.bar.pack(fill="x", pady=(4, 8))
        ttk.Label(live, text="Słyszę:", style="Muted.TLabel").pack(anchor="w")
        self.l_slysze = ttk.Label(live, text="—", style="Card.TLabel", wraplength=480, font=("Segoe UI", 11))
        self.l_slysze.pack(anchor="w", fill="x")

        f = ttk.Frame(root, padding=14, style="Card.TFrame")
        f.pack(fill="x", padx=18, pady=6)
        f.columnconfigure(1, weight=1)
        r = 0

        def wiersz(label, widget):
            nonlocal r
            ttk.Label(f, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=r, column=1, sticky="ew", pady=4)
            r += 1

        self.v_url = tk.StringVar(value=self.cfg["ha_url"])
        wiersz("Home Assistant", ttk.Entry(f, textvariable=self.v_url))
        self.v_tok = tk.StringVar(value=self.cfg.get("token", ""))
        wiersz("Token HA", ttk.Entry(f, textvariable=self.v_tok, show="•"))
        self.mics = []
        try:
            self.mics = [n for _, n in Z.lista_mikrofonow()]
        except Exception as e:
            self.log("Nie mogę odczytać mikrofonów: %s" % e)
        self.v_mic = tk.StringVar(value=self.cfg.get("mikrofon") or "Domyślny (Windows)")
        wiersz("Mikrofon", ttk.Combobox(f, textvariable=self.v_mic, values=["Domyślny (Windows)"] + self.mics, state="readonly"))
        self.v_slowa = tk.StringVar(value=", ".join(self.cfg["slowa_budzace"]))
        wiersz("Słowa budzące", ttk.Entry(f, textvariable=self.v_slowa))
        self.v_prog = tk.DoubleVar(value=float(self.cfg.get("prog_glosu", 2.6)))
        wiersz("Czułość na mowę", ttk.Scale(f, from_=5.0, to=1.4, variable=self.v_prog))
        self.v_cisza = tk.DoubleVar(value=float(self.cfg.get("czulosc_ciszy", 1.0)))
        wiersz("Pauza kończąca", ttk.Scale(f, from_=0.5, to=2.5, variable=self.v_cisza))
        self.v_dz = tk.BooleanVar(value=self.cfg.get("dzwiek", True))
        self.v_roz = tk.BooleanVar(value=self.cfg.get("rozmowa", True))
        self.v_cl = tk.BooleanVar(value=self.cfg.get("claude_cli", True))
        self.v_auto = tk.BooleanVar(value=Z.jest_autostart())
        ch = ttk.Frame(f, style="Card.TFrame")
        ch.grid(row=r, column=0, columnspan=2, sticky="w", pady=(6, 0))
        for txt, var in (("Dźwięk po słowie „Zofia”", self.v_dz), ("Tryb rozmowy", self.v_roz),
                         ("„zapytaj Claude” (Claude Code)", self.v_cl), ("Uruchamiaj z Windows", self.v_auto)):
            ttk.Checkbutton(ch, text=txt, variable=var).pack(anchor="w")

        b = ttk.Frame(root, padding=(18, 6))
        b.pack(fill="x")
        self.b_start = ttk.Button(b, text="▶  Zapisz i uruchom", style="Acc.TButton", command=self.start)
        self.b_start.pack(side="left")
        ttk.Button(b, text="■  Stop", command=self.zatrzymaj).pack(side="left", padx=8)
        ttk.Button(b, text="Token – jak?", command=self.pomoc_token).pack(side="right")
        self.b_akt = ttk.Button(b, text="⬆ Aktualizuj", style="Acc.TButton", command=self.aktualizuj)
        self._akt = None
        threading.Thread(target=self._sprawdz_akt, daemon=True).start()

        lg = ttk.Frame(root, padding=(18, 6, 18, 16))
        lg.pack(fill="both", expand=True)
        self.t_log = tk.Text(lg, height=8, bg=CARD, fg=MUTED, insertbackground=INK, relief="flat", font=("Consolas", 9), wrap="word")
        self.t_log.pack(fill="both", expand=True)

        root.protocol("WM_DELETE_WINDOW", self.zamknij)
        root.after(80, self.pompuj)
        if "--start" in sys.argv and self.cfg.get("token"):
            root.after(400, self.start)
        if "--ukryj" in sys.argv:
            root.iconify()

    # ---- hooki wołane z wątku asystenta (kolejka → wątek okna)
    def log(self, t):
        self.q.put(("log", t))

    def status(self, t):
        self.q.put(("status", t))

    def slysze(self, t):
        self.q.put(("slysze", t))

    def poziom(self, v):
        self._poziom = v

    def pompuj(self):
        try:
            while True:
                k, v = self.q.get_nowait()
                if k == "log":
                    self.t_log.insert("end", v + "\n")
                    self.t_log.see("end")
                elif k == "status":
                    kol = OK if v.startswith(("Nasłuch", "Słucham")) else (ACC if v.startswith(("Myślę", "Mówię")) else MUTED)
                    self.l_status.configure(text=v, foreground=kol)
                elif k == "slysze":
                    self.l_slysze.configure(text=v)
                elif k == "akt":
                    self.b_akt.configure(text="⬆ Aktualizuj do " + v)
                    self.b_akt.pack(side="right", padx=8)
                    self.t_log.insert("end", "Jest nowa wersja %s – kliknij „Aktualizuj”.\n" % v)
        except queue.Empty:
            pass
        self.bar["value"] = 100 * getattr(self, "_poziom", 0)
        self.root.after(80, self.pompuj)

    # ---- akcje
    def zapisz(self):
        c = self.cfg
        c["ha_url"] = self.v_url.get().strip().rstrip("/")
        c["token"] = self.v_tok.get().strip()
        m = self.v_mic.get()
        c["mikrofon"] = None if m.startswith("Domyślny") else m
        c["slowa_budzace"] = [w.strip() for w in self.v_slowa.get().split(",") if w.strip()] or ["zofia"]
        c["prog_glosu"] = round(self.v_prog.get(), 2)
        c["czulosc_ciszy"] = round(self.v_cisza.get(), 2)
        c["dzwiek"], c["rozmowa"], c["claude_cli"] = self.v_dz.get(), self.v_roz.get(), self.v_cl.get()
        Z.zapisz_cfg(c)
        try:
            Z.autostart() if self.v_auto.get() else Z.usun_autostart()
        except Exception as e:
            self.log("Autostart: %s" % e)

    def start(self):
        self.zapisz()
        if not self.cfg["token"]:
            messagebox.showwarning("Zofia", "Wklej token Home Assistanta (przycisk „Token – jak?”).")
            return
        self.zatrzymaj()
        self.stop = threading.Event()
        self.status("Uruchamiam…")
        self.log("Pierwsze uruchomienie pobiera polski model mowy (~50 MB), to chwilę potrwa." if not Z.os.path.isdir(Z.MODEL_DIR) else "Start…")

        def run(stop):
            try:
                Z.petla(self.cfg, stop)
            except Exception as e:
                self.log("NIE MOGĘ wystartować: %s" % e)
                self.status("Błąd – zobacz log")

        self.watek = threading.Thread(target=run, args=(self.stop,), daemon=True)
        self.watek.start()

    def zatrzymaj(self):
        if self.stop:
            self.stop.set()
        if self.watek and self.watek.is_alive():
            self.watek.join(timeout=3)
        self.watek = None

    def _sprawdz_akt(self):
        a = Z.sprawdz_aktualizacje()
        if a:
            self._akt = a
            self.q.put(("akt", a[0]))

    def aktualizuj(self):
        if not self._akt:
            return
        if not messagebox.askyesno("Zofia", "Pobrać i zainstalować wersję %s? Zofia uruchomi się ponownie." % self._akt[0]):
            return
        self.zatrzymaj()
        self.log("Pobieram %s…" % self._akt[0])
        self.root.update()
        try:
            Z.aktualizuj(self._akt[1])
        except Exception as e:
            messagebox.showerror("Zofia", "Nie udało się zaktualizować: %s" % e)

    def pomoc_token(self):
        messagebox.showinfo("Token Home Assistanta",
                            "1. Otwórz Home Assistanta w przeglądarce.\n2. Kliknij swój profil (lewy dolny róg).\n"
                            "3. Zakładka „Bezpieczeństwo” → „Tokeny długoterminowe” → „Utwórz token”.\n"
                            "4. Nazwa: Zofia → skopiuj token i wklej tutaj.\n\nToken zostaje tylko na tym komputerze.")
        try:
            webbrowser.open(self.v_url.get().strip().rstrip("/") + "/profile/security")
        except Exception:
            pass

    def zamknij(self):
        self.zatrzymaj()
        self.root.destroy()


def main():
    root = tk.Tk()
    Okno(root)
    root.mainloop()


if __name__ == "__main__":
    main()
