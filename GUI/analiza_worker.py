"""Worker: odtwarza film i analizuje go w tle. Działa w osobnym wątku (QThread)."""

import time
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from GUI.adapter_csv import BladCsv
from GUI.potok import PotokAnaliza, analizowane_stawy, srednia_si, wybierz_potok

FPS_DOMYSLNY = 30  # gdy plik nie podaje fps albo nie ma pliku
BUDZET_PORCJI_S = 0.02  # ile analiza pracuje naraz, zanim odda pętlę zdarzeń
KROK_POSTEPU = 10  # co ile klatek wysyłamy postęp
NAGRANIA_DIR = Path(__file__).resolve().parent.parent / "data" / "nagrania"  # folder nagrań z podglądu


class AnalizaWorker(QObject):
    """Odtwarza film i analizuje go. Potok wybiera wybierz_potok."""

    source_opened = Signal(dict)  # fps, liczba klatek, długość
    frame_processed = Signal(np.ndarray, dict)  # klatka BGR i wynik klatki
    brak_wynikow = Signal()  # wyświetlana klatka nie ma zapamiętanego wyniku
    analiza_start = Signal(int)  # liczba klatek do analizy
    postep = Signal(int)  # ile klatek już przeanalizowano
    analiza_zakonczona = Signal(bool)  # True: gotowe; False: anulowana albo błąd
    wyniki_calego_filmu = Signal(list)  # lekkie wyniki: frame_idx, timestamp, si
    event_detected = Signal(dict)  # zdarzenie asymetrii
    ocena_cwiczenia = Signal(dict)  # ocena ćwiczenia z ustawień ("exercise") dla całego filmu
    finished = Signal()  # koniec pliku przy odtwarzaniu
    error = Signal(str)  # komunikat błędu
    dane_zrodla = Signal(dict)  # skąd dane (CSV czy MediaPipe) i ostrzeżenie
    tryb_zywy = Signal(bool)  # podgląd na żywo włączony (True) albo wyłączony (False)
    nagrywanie = Signal(bool)  # nagrywanie podglądu włączone (True) albo wyłączone (False)
    nagranie_zapisane = Signal(str)  # ścieżka zamkniętego pliku nagrania

    def __init__(self):
        super().__init__()
        self._cap = None  # plik do odtwarzania; None = tryb bez pliku
        self._sciezka = None
        self._fps = FPS_DOMYSLNY
        self._liczba_klatek = None
        self._klatka = 0  # kolejna klatka do odtworzenia
        self._ustawienia = {}
        self._ostrzezenie_csv = None
        self._potok = None  # ustawiany przy otwarciu filmu
        self._wyniki_surowe = None  # pełne wyniki całego filmu {frame_idx: wynik}; None, gdy brak
        self._wyniki_w_toku = {}  # wyniki analizy w trakcie
        self._analiza_numer = 0  # numer następnej klatki do analizy
        self._ostatnio_pokazana = None  # numer klatki wysłanej do GUI; po końcu analizy wysyłamy ją ponownie

        self._timer = QTimer(self)  # odtwarzanie: co 1/fps
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(max(1, round(1000 / self._fps)))
        self._timer.timeout.connect(self._krok)

        self._timer_analizy = QTimer(self)  # analiza: porcja po porcji
        self._timer_analizy.setInterval(0)
        self._timer_analizy.timeout.connect(self._krok_analizy)

        self._kamera = None  # VideoCapture podglądu na żywo; None poza trybem
        self._kamera_plik = False  # True: udawana kamera z pliku (tempo = fps pliku)
        self._zywy_aktywny = False
        self._zywy_fps = FPS_DOMYSLNY
        self._zywy_licznik = 0  # numer kolejnej klatki podglądu
        self._zywy_start = 0.0  # perf_counter przy starcie kamery
        self._zywy_ostatni_ms = -1
        self._timer_zywy = QTimer(self)  # podgląd: co 1/fps dla pliku, bez przerwy dla kamery
        self._timer_zywy.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer_zywy.timeout.connect(self._krok_zywy)
        self._zywy_czasy = deque(maxlen=60)  # czasy ostatnich odczytów, do zmierzenia fps
        self._zywy_rozmiar = None  # (szerokość, wysokość) ostatniej klatki podglądu
        self._zapis = None  # cv2.VideoWriter nagrania; None, gdy nie nagrywamy
        self._zapis_sciezka = None
        self._ostatnie_nagranie = None  # ścieżka zamkniętego nagrania, czeka na wysłanie do GUI

    # Sloty: wywoływane przez GUI sygnałami
    @Slot(str)
    def open_source(self, sciezka):
        """Otwiera plik, wybiera potok i startuje analizę."""
        self._otworz(sciezka)

    @Slot(bool)
    def odtwarzaj(self, wlaczone):
        """True: odtwarzanie od bieżącej klatki. False: pauza."""
        if wlaczone:
            self._timer.start()
        else:
            self._timer.stop()

    @Slot()
    def anuluj(self):
        """Przerywa analizę i odrzuca wyniki częściowe."""
        if not self._timer_analizy.isActive():
            return
        self._zatrzymaj_analize()
        self.analiza_zakonczona.emit(False)

    @Slot()
    def reset(self):
        """Wraca na pierwszą klatkę i wysyła wyniki ponownie (albo startuje analizę)."""
        if self._cap is None:
            return
        self._timer.stop()
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        self._klatka = 0
        self._ostatnio_pokazana = None
        if self._wyniki_surowe is not None:
            self._przelicz_i_wyslij()
        else:
            self._zacznij_analize()

    @Slot(int)
    def seek(self, numer_klatki):
        """Przewija do klatki i wysyła jej wynik. Stan odtwarzania się nie zmienia."""
        if self._cap is None:
            return
        if self._liczba_klatek is not None:
            numer_klatki = min(max(numer_klatki, 0), self._liczba_klatek - 1)
        try:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, numer_klatki)
            ok, ramka = self._cap.read()
            if not ok:
                self.error.emit(f"Nie udało się odczytać klatki {numer_klatki}")
                return
            # OpenCV może przeskoczyć do klatki kluczowej, więc numer bierzemy z pliku
            numer_faktyczny = int(self._cap.get(cv2.CAP_PROP_POS_FRAMES)) - 1
            self._klatka = numer_faktyczny + 1
            self._wyslij_klatke(ramka, numer_faktyczny)
        except Exception as blad:
            self.error.emit(f"Przewijanie: {blad}")

    @Slot(dict)
    def set_settings(self, ustawienia):
        """Zapisuje ustawienia i przelicza część lekką, jeśli analiza jest gotowa."""
        self._ustawienia = dict(ustawienia)
        if self._wyniki_surowe is not None:
            self._przelicz_i_wyslij()
            if self._cap is not None:
                self.seek(max(self._klatka - 1, 0))

    @Slot()
    def zamknij(self):
        """Zatrzymuje budziki i zwalnia pliki przed zamknięciem okna."""
        self._timer.stop()
        self._zwolnij_zywy()
        self._zatrzymaj_analize()
        self._zwolnij_plik()
        self._zakonczy_potok()

    # Podgląd na żywo: kamera albo plik (udawana kamera). Osobny odczyt, potok tylko na czas podglądu.
    @Slot(object)
    def start_zywy(self, zrodlo):
        """Start podglądu. zrodlo: numer kamery (int) albo ścieżka pliku (wtedy tempo = fps pliku)."""
        self._zatrzymaj_analize()
        self._timer.stop()
        self._zwolnij_plik()
        self._zakonczy_potok()
        self._potok = None
        self._wyniki_surowe = None
        self._zwolnij_zywy()
        plik = isinstance(zrodlo, str)
        if plik:
            cap = cv2.VideoCapture(zrodlo)
        else:
            cap = cv2.VideoCapture(zrodlo, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(zrodlo)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        if not cap.isOpened():
            cap.release()
            self.tryb_zywy.emit(False)
            opis = "pliku" if plik else f"kamery nr {zrodlo}"
            self.error.emit(f"Nie udało się otworzyć {opis} (zajęta albo nieobecna)")
            return
        fps = cap.get(cv2.CAP_PROP_FPS)
        fps = fps if fps and fps > 0 else FPS_DOMYSLNY
        potok = PotokAnaliza()
        try:
            potok.rozpocznij()
        except Exception as blad:
            cap.release()
            self.tryb_zywy.emit(False)
            self.error.emit(f"Nie udało się uruchomić analizy: {blad}")
            return
        self._potok = potok
        self._kamera = cap
        self._kamera_plik = plik
        self._zywy_fps = fps
        self._zywy_licznik = 0
        self._zywy_start = time.perf_counter()
        self._zywy_ostatni_ms = -1
        self._zywy_czasy.clear()
        self._zywy_aktywny = True
        self._timer_zywy.setInterval(max(1, round(1000 / fps)) if plik else 0)
        self._timer_zywy.start()
        self.tryb_zywy.emit(True)

    @Slot()
    def stop_zywy(self):
        """Zatrzymuje podgląd i zwalnia kamerę. Nagranie w toku zostaje najpierw zamknięte."""
        self._zwolnij_zywy()
        self.tryb_zywy.emit(False)
        self._wyslij_nagranie()

    def _zwolnij_zywy(self):
        """Zatrzymuje odczyt, zwalnia kamerę i potok podglądu. Bez sygnałów do GUI."""
        self._timer_zywy.stop()
        self._zamknij_zapis()
        if self._kamera is not None:
            self._kamera.release()
            self._kamera = None
        if self._zywy_aktywny:
            self._zywy_aktywny = False
            self._zakonczy_potok()
            self._potok = None

    def _krok_zywy(self):
        """Jedna klatka podglądu: odczyt, analiza, wysyłka do GUI."""
        try:
            ok, ramka = self._kamera.read()
            if not ok:
                self._zwolnij_zywy()
                self.tryb_zywy.emit(False)
                self._wyslij_nagranie()
                if not self._kamera_plik:
                    self.error.emit("Kamera przestała dawać obraz")
                return
            odczyt = time.perf_counter()
            self._zywy_czasy.append(odczyt)
            h, w = ramka.shape[:2]
            self._zywy_rozmiar = (w, h)
            if self._zapis is not None:
                self._zapis.write(ramka)  # nagranie: oryginalna klatka, bez szkieletu i lustra
            if self._kamera_plik:
                czas_s = self._zywy_licznik / self._zywy_fps
            else:
                czas_s = odczyt - self._zywy_start
            # Czas w ms musi rosnąć (MediaPipe w trybie VIDEO). +0,0005 s, żeby zaokrąglenie float nie zabrało 1 ms
            ms = max(self._zywy_ostatni_ms + 1, int(czas_s * 1000))
            self._zywy_ostatni_ms = ms
            wynik = self._potok.analizuj_klatke(ramka, self._zywy_licznik, ms / 1000 + 0.0005)
            if wynik["si"] is not None:
                # Średnia tylko z wybranych stawów, tak jak w przeglądzie pliku
                wynik["si"]["total"] = srednia_si(wynik["si"], analizowane_stawy(self._ustawienia))
            self._zywy_licznik += 1
            self.frame_processed.emit(ramka, wynik)
        except Exception as blad:
            self._zwolnij_zywy()
            self.tryb_zywy.emit(False)
            self._wyslij_nagranie()
            self.error.emit(f"Podgląd: {blad}")

    # Nagrywanie podglądu: zapis w tempie zmierzonego fps podglądu
    @Slot()
    def start_nagrywania(self):
        if not self._zywy_aktywny or self._zapis is not None or self._zywy_rozmiar is None:
            return
        NAGRANIA_DIR.mkdir(parents=True, exist_ok=True)
        sciezka = NAGRANIA_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}.mp4"
        w, h = self._zywy_rozmiar
        zapis = cv2.VideoWriter(str(sciezka), cv2.VideoWriter_fourcc(*"mp4v"), self._zmierz_fps(), (w, h))
        if not zapis.isOpened():
            self.nagrywanie.emit(False)
            self.error.emit("Nie udało się utworzyć pliku nagrania")
            return
        self._zapis = zapis
        self._zapis_sciezka = sciezka
        self.nagrywanie.emit(True)

    @Slot()
    def stop_nagrywania(self):
        self._zamknij_zapis()
        self.nagrywanie.emit(False)
        self._wyslij_nagranie()

    def _zmierz_fps(self):
        """Fps z ostatnich odczytów podglądu; bez danych – domyślny."""
        czasy = self._zywy_czasy
        if len(czasy) < 2 or czasy[-1] <= czasy[0]:
            return FPS_DOMYSLNY
        return (len(czasy) - 1) / (czasy[-1] - czasy[0])

    def _zamknij_zapis(self):
        """Zamyka plik nagrania (jeśli trwa) i zapamiętuje jego ścieżkę. Bez sygnałów."""
        if self._zapis is None:
            return
        self._zapis.release()
        self._ostatnie_nagranie = str(self._zapis_sciezka)
        self._zapis = None

    def _wyslij_nagranie(self):
        if self._ostatnie_nagranie is not None:
            self.nagranie_zapisane.emit(self._ostatnie_nagranie)
            self._ostatnie_nagranie = None

    # Otwieranie pliku
    def _otworz(self, sciezka):
        self._zwolnij_zywy()
        self._zatrzymaj_analize()
        self._timer.stop()
        self._zwolnij_plik()
        cap = cv2.VideoCapture(sciezka)
        if not cap.isOpened():
            self._sciezka = None
            self.error.emit(f"Nie udało się otworzyć pliku: {sciezka} (zły format lub brak kodeka)")
            return
        fps = cap.get(cv2.CAP_PROP_FPS)
        fps = fps if fps and fps > 0 else FPS_DOMYSLNY
        liczba_klatek = self._policz_klatki(cap)  # CAP_PROP_FRAME_COUNT bywa błędny; grab() przesuwa na koniec
        if liczba_klatek == 0:
            cap.release()
            self._sciezka = None
            self.error.emit(f"Plik nie zawiera klatek: {sciezka}")
            return
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # wracamy na pierwszą klatkę
        self._cap = cap
        self._sciezka = sciezka
        self._fps = fps
        self._liczba_klatek = liczba_klatek
        self._timer.setInterval(max(1, round(1000 / self._fps)))
        self._klatka = 0
        self._ostatnio_pokazana = None
        self._zakonczy_potok()
        self._wybierz_potok_dla(sciezka)
        self.source_opened.emit(
            {
                "path": sciezka,
                "fps": self._fps,
                "frame_count": liczba_klatek,
                "duration": liczba_klatek / self._fps,
            }
        )
        self._wyslij_zrodlo()
        self._zacznij_analize()

    def _wybierz_potok_dla(self, sciezka):
        """Wybiera potok; uszkodzony CSV zastępujemy analizą MediaPipe z ostrzeżeniem."""
        self._ostrzezenie_csv = None
        try:
            self._potok = wybierz_potok(sciezka)
        except BladCsv as blad:
            self._potok = PotokAnaliza()
            self._ostrzezenie_csv = str(blad)

    def _zakonczy_potok(self):
        """Zwalnia zasoby bieżącego potoku, zanim zostanie zastąpiony albo zamknięte okno."""
        if self._potok is not None:
            self._potok.zakoncz()

    def _wyslij_zrodlo(self):
        """Wysyła GUI informację o źródle danych i ewentualnym ostrzeżeniu."""
        info = self._potok.opis_zrodla()
        ostrzezenie = self._ostrzezenie_csv
        klatek = info.get("klatek")
        if klatek is not None and self._liczba_klatek is not None and abs(self._liczba_klatek - klatek) > 2:
            ostrzezenie = f"liczba klatek nie zgadza się: film {self._liczba_klatek}, CSV {klatek}"
        info["ostrzezenie"] = ostrzezenie
        self.dane_zrodla.emit(info)

    def _zwolnij_plik(self):
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    @staticmethod
    def _policz_klatki(cap):
        """Liczy klatki przez grab(), które nie dekoduje obrazu."""
        liczba = 0
        while cap.grab():
            liczba += 1
        return liczba

    # Analiza całego filmu, porcjami. Jedyne miejsce, gdzie potok liczy klatki.
    def _zacznij_analize(self):
        self._zatrzymaj_analize()
        self._timer.stop()
        self._wyniki_surowe = None
        try:
            self._potok.rozpocznij()
        except Exception as blad:  # np. brak modelu MediaPipe i brak sieci do jego pobrania
            self.error.emit(f"Nie udało się uruchomić analizy: {blad}")
            self.analiza_zakonczona.emit(False)
            return
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # analiza czyta od pierwszej klatki, tym samym odczytem
        self._analiza_numer = 0
        self._wyniki_w_toku = {}
        self.analiza_start.emit(self._liczba_klatek)
        self._timer_analizy.start()

    def _krok_analizy(self):
        """Analizuje klatki przez BUDZET_PORCJI_S, potem oddaje pętlę zdarzeń."""
        koniec_porcji = time.perf_counter() + BUDZET_PORCJI_S
        try:
            while time.perf_counter() < koniec_porcji:
                if self._analiza_numer >= self._liczba_klatek:
                    self._zakoncz_analize()
                    return
                ok, ramka = self._cap.read()
                if not ok:
                    raise RuntimeError(f"nie udało się odczytać klatki {self._analiza_numer}")
                numer = self._analiza_numer
                self._wyniki_w_toku[numer] = self._potok.analizuj_klatke(ramka, numer, numer / self._fps)
                self._analiza_numer += 1
                if self._analiza_numer % KROK_POSTEPU == 0:
                    self.postep.emit(self._analiza_numer)
        except Exception as blad:
            self._zatrzymaj_analize()
            self.error.emit(f"Analiza: {blad}")
            self.analiza_zakonczona.emit(False)

    def _zakoncz_analize(self):
        self._timer_analizy.stop()
        self._przywroc_pozycje()
        self._wyniki_surowe = self._wyniki_w_toku
        self._wyniki_w_toku = {}
        self.postep.emit(self._analiza_numer)
        self._przelicz_i_wyslij()
        # Klatka pokazana przed analizą (np. po wczytaniu CSV) dostaje teraz swój wynik
        if self._ostatnio_pokazana is not None:
            self.seek(self._ostatnio_pokazana)
        self.analiza_zakonczona.emit(True)

    def _zatrzymaj_analize(self):
        """Zatrzymuje analizę i odrzuca wyniki częściowe. Można wywołać, gdy analiza nie trwa."""
        self._timer_analizy.stop()
        self._przywroc_pozycje()
        self._wyniki_w_toku = {}

    def _przywroc_pozycje(self):
        """Analiza przesuwa odczyt do przodu; wracamy na klatkę, na której stoi odtwarzanie."""
        if self._cap is not None:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, self._klatka)

    def _przelicz_i_wyslij(self):
        """Część lekka na zapamiętanych wynikach; wysyła wykres, zdarzenia i ocenę ćwiczenia."""
        try:
            wyniki, zdarzenia, ocena = self._potok.przelicz_lekkie(list(self._wyniki_surowe.values()), self._ustawienia)
        except Exception as blad:
            self.error.emit(f"Przeliczenie wyników: {blad}")
            return
        self.wyniki_calego_filmu.emit(wyniki)
        for zdarzenie in zdarzenia:
            self.event_detected.emit(zdarzenie)
        self.ocena_cwiczenia.emit(ocena)

    # Odtwarzanie: obraz z pliku, wynik z zapamiętanej analizy (bez liczenia)
    def _krok(self):
        """Wysyła kolejną klatkę (wywoływane przez budzik)."""
        try:
            if self._cap is None:
                ramka = np.zeros((480, 640, 3), dtype=np.uint8)  # czarna klatka bez pliku
            else:
                ok, ramka = self._cap.read()
                if not ok:
                    self._timer.stop()
                    self.finished.emit()
                    return
            self._wyslij_klatke(ramka, self._klatka)
            self._klatka += 1
        except Exception as blad:
            self._timer.stop()
            self.error.emit(f"Odtwarzanie: {blad}")

    def _wyslij_klatke(self, ramka, numer):
        """Wysyła klatkę z zapamiętanym wynikiem. Bez wyniku – klatka z pustym wynikiem i komunikatem."""
        wynik = self._wyniki_surowe.get(numer) if self._wyniki_surowe is not None else None
        if wynik is None:
            self.brak_wynikow.emit()
            wynik = {"frame_idx": numer, "timestamp": round(numer / self._fps, 3), "angles": None, "si": None, "landmarks": None}
        else:
            wynik = _kopia_dla_gui(wynik)
        self._ostatnio_pokazana = numer
        self.frame_processed.emit(ramka, wynik)


def _kopia_dla_gui(wynik):
    """Kopia wyniku dla GUI. Osobna kopia si, bo przelicz_lekkie zmienia si.total w zapamiętanym wyniku."""
    kopia = dict(wynik)
    if wynik.get("si") is not None:
        kopia["si"] = dict(wynik["si"])
    return kopia
