import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QMetaObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from GUI.analiza_worker import AnalizaWorker
from GUI.gui_data_format import bezpieczny_odczyt
from GUI.kolory import PROG_ALARMU_DOMYSLNY, PROG_OSTRZEZENIA_DOMYSLNY
from GUI.panel_oceny import PanelOceny
from GUI.seek_bar import SeekBar
from GUI.settings_panel import SettingsPanel
from GUI.side_panel import SidePanel
from GUI.szkielet import kolory_stawow, rysuj_szkielet
from GUI.timeline_widget import TimelineWidget
from GUI.video_widget import VideoWidget

# Ile wyników trzymamy w pamięci, gdy nie znamy długości filmu (np. kamera). Dla filmu limit to jego liczba klatek.
MAX_PUNKTOW = 30 * 60 * 60

# Ile sekund wykresu widać na żywo; starsze wyniki są usuwane z bufora
OKNO_ZYWE_S = 60.0

# Domyślny folder okna wyboru pliku: <projekt>/data
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _lekki(wynik):
    """Wpis bufora do wykresu: czas i symetria ogólna. Kąty i punkty wykres nie potrzebuje."""
    return {"timestamp": bezpieczny_odczyt(wynik, "timestamp"), "si": {"total": bezpieczny_odczyt(wynik, "si", "total")}}


def _lustrzane_punkty(landmarks):
    """Odbicie lustrzane punktów (x → 1 − x). Brak punktów zostaje bez zmian."""
    if not landmarks:
        return landmarks
    return {nazwa: None if punkt is None else (1.0 - punkt[0], punkt[1], punkt[2]) for nazwa, punkt in landmarks.items()}


def czas_na_klatke(czas_s, fps, liczba_klatek):
    """Zamienia czas z wykresu na numer klatki i przycina do zakresu filmu.

    Klatka N ma czas N / fps, więc odwrotnie: numer = czas · fps, zaokrąglony do pełnej klatki.
    """
    numer = round(czas_s * fps)
    return min(max(numer, 0), liczba_klatek - 1)


class MainWindow(QMainWindow):
    """Główne okno aplikacji.

    QMainWindow ma gotowe miejsca na pasek narzędzi, pasek stanu
    i jeden widżet centralny.
    """

    # Sygnały z GUI do workera. Okno wysyła sygnał, a worker odbiera go w swoim wątku.
    sygnal_otworz = Signal(str)  # ścieżka do pliku wideo
    sygnal_odtwarzanie = Signal(bool)  # True: odtwarzanie (wznowienie), False: pauza
    sygnal_reset = Signal()  # od nowa, na pierwszą klatkę
    sygnal_przewin = Signal(int)  # numer klatki, do której przewijamy
    sygnal_ustawienia = Signal(dict)  # progi, ćwiczenie i stawy (format z format_danych_gui.md)
    sygnal_anuluj = Signal()  # przerwanie analizy całego filmu
    sygnal_zywy_start = Signal(object)  # numer kamery (int) albo ścieżka pliku (udawana kamera)
    sygnal_zywy_stop = Signal()  # zatrzymanie podglądu na żywo
    sygnal_nagrywanie_start = Signal()  # nagrywanie podglądu (tylko w trakcie podglądu)
    sygnal_nagrywanie_stop = Signal()

    def __init__(self):
        super().__init__()  # konstruktor QMainWindow; bez tego okno się nie zbuduje
        self.setWindowTitle("Analiza symetrii – rehabilitacja")
        self.resize(1100, 700)

        self._wyniki = {}  # {numer klatki: wynik}; najstarszy wpis jest pierwszy
        self._limit_wynikow = MAX_PUNKTOW  # ustawiany na liczbę klatek, gdy worker potwierdzi film
        self._zdarzenia = {}  # {(staw, start): zdarzenie}
        self._wyniki_zmienione = False  # czy wykres trzeba przerysować przy najbliższym odświeżeniu
        self._biezaca_klatka = 0  # numer klatki, którą właśnie pokazujemy
        self._ostatni_czas = 0.0
        self._ostatnia = None  # ostatnia klatka i jej wynik, do przerysowania
        self._pokaz_szkielet = True  # stan przełącznika „Pokaż szkielet”
        self._progi = (PROG_OSTRZEZENIA_DOMYSLNY, PROG_ALARMU_DOMYSLNY)  # (uwaga, alarm) do kolorów kółek
        self._analizowane = []  # stawy wybrane w ustawieniach, ustawiane w _na_ustawienia
        self._film_gotowy = False  # worker potwierdził otwarcie pliku
        self._zajete = False  # trwa otwieranie albo analiza (blokady: _odswiez_blokady)
        self._zywy = False  # trwa podgląd na żywo (kamera albo plik udawany)
        self._zywy_czeka = False  # przyszła nowa klatka podglądu, do narysowania przez timer
        self._nagrywa = False  # trwa nagrywanie podglądu
        self._t_nagrania = 0.0  # perf_counter przy starcie nagrywania (do licznika w pasku stanu)

        # Informacje o otwartym pliku. Ustawiamy je, gdy worker potwierdzi otwarcie.
        self._info_danych = None  # skąd są dane (CSV czy MediaPipe), z sygnału dane_zrodla
        self._nazwa_pliku = None
        self._fps = None
        self._dlugosc = None  # w sekundach; None, gdy nieznana albo brak pliku
        self._liczba_klatek = None  # None, gdy nieznana albo brak pliku

        self._utworz_pasek_narzedzi()
        self.setCentralWidget(self._utworz_uklad())
        self._utworz_pasek_stanu()
        self._utworz_watek()
        self._utworz_odswiezanie()
        # Start aplikacji: worker i wykres dostają ustawienia z panelu, zanim ktokolwiek je zmieni
        self._na_ustawienia(self._panel_ustawien.pobierz_ustawienia())
        self.statusBar().showMessage("Gotowe – otwórz plik wideo")

    # Pasek narzędzi----------
    def _utworz_pasek_narzedzi(self):
        pasek = QToolBar("Narzędzia")
        self.addToolBar(pasek)

        self._akcja_otworz = QAction("Otwórz plik", self)
        self._akcja_otworz.triggered.connect(self._otworz_plik)
        pasek.addAction(self._akcja_otworz)

        # Przełącznik podglądu na żywo. Shift + klik otwiera plik wideo zamiast kamery (udawana kamera)
        self._akcja_kamera = QAction("Kamera", self)
        self._akcja_kamera.setCheckable(True)
        self._akcja_kamera.setToolTip("Podgląd z kamery (Shift + klik: plik wideo zamiast kamery)")
        self._akcja_kamera.triggered.connect(self._klik_kamera)
        pasek.addAction(self._akcja_kamera)

        # Przycisk przełącznik: wciśnięty = gra, zwolniony = pauza
        self._akcja_start = QAction("Start", self)
        self._akcja_start.setCheckable(True)
        self._akcja_start.toggled.connect(self._przelacz_start_stop)
        # Dopóki nie ma załadowanego filmu, nie ma czego odtwarzać. Odblokowuje go _na_zrodlo.
        self._akcja_start.setEnabled(False)
        self._akcja_start.setToolTip("Najpierw otwórz plik wideo")
        pasek.addAction(self._akcja_start)

        # Reset wraca na pierwszą klatkę i czyści wyniki
        self._akcja_reset = QAction("Reset", self)
        self._akcja_reset.triggered.connect(self._reset)
        pasek.addAction(self._akcja_reset)

        self._akcja_szkielet = QAction("Pokaż szkielet", self)
        self._akcja_szkielet.setCheckable(True)
        self._akcja_szkielet.setChecked(True)
        self._akcja_szkielet.toggled.connect(self._przelacz_szkielet)
        pasek.addAction(self._akcja_szkielet)

        # Nagrywanie działa tylko w trakcie podglądu (blokady: _odswiez_blokady)
        self._akcja_nagrywaj = QAction("Nagrywaj", self)
        self._akcja_nagrywaj.setCheckable(True)
        self._akcja_nagrywaj.setEnabled(False)
        self._akcja_nagrywaj.triggered.connect(self._klik_nagrywaj)
        pasek.addAction(self._akcja_nagrywaj)

        # Lustro działa tylko w podglądzie na żywo (tylko wyświetlanie, analiza idzie z oryginału)
        self._akcja_lustro = QAction("Lustro", self)
        self._akcja_lustro.setCheckable(True)
        self._akcja_lustro.setChecked(True)
        self._akcja_lustro.toggled.connect(lambda *_: self._pokaz_klatke())
        pasek.addAction(self._akcja_lustro)


    # Układ: trzy QSplitter zagnieżdżone w sobie--------------------
    def _utworz_uklad(self):
        # Poziomy splitter: [wideo z suwakiem | panel boczny]
        gorna = QSplitter(Qt.Orientation.Horizontal)
        # Bez tego przeciągnięcie granicy do końca chowa panel do zera i jego zawartość znika
        gorna.setChildrenCollapsible(False)
        gorna.addWidget(self._utworz_panel_wideo())
        gorna.addWidget(self._utworz_panel_boczny())
        gorna.setStretchFactor(0, 3)  # przy zmianie rozmiaru okna wideo rośnie szybciej
        gorna.setStretchFactor(1, 1)

        # Pionowy splitter: [górna część | timeline]
        calosc = QSplitter(Qt.Orientation.Vertical)
        calosc.setChildrenCollapsible(False)  # jak wyżej: wykres i górna część nie mogą zniknąć
        calosc.addWidget(gorna)
        calosc.addWidget(self._utworz_panel_timeline())
        calosc.setStretchFactor(0, 4)
        calosc.setStretchFactor(1, 1)
        calosc.setSizes([500, 150])  # początkowa wysokość w pikselach
        return calosc

    def _utworz_panel_boczny(self):
        # Pionowy splitter: [kąty i ostrzeżenia | ustawienia]
        boczny = QSplitter(Qt.Orientation.Vertical)
        boczny.setChildrenCollapsible(False)  # ostrzeżenia i ustawienia nie mogą zniknąć
        # Górna część to zakładki: kąty i ostrzeżenia, ocena ćwiczenia
        zakladki = QTabWidget()
        zakladki.addTab(self._utworz_panel_katow(), "Kąty i ostrzeżenia")
        self._panel_oceny = PanelOceny()
        zakladki.addTab(self._panel_oceny, "Ocena ćwiczenia")
        boczny.addWidget(zakladki)
        boczny.addWidget(self._utworz_panel_ustawien())
        # Ustawienia startują w najmniejszym rozmiarze, w jakim się jeszcze mieszczą (minimum panelu).
        # Dzięki temu lista ostrzeżeń ma najwięcej miejsca. Przy zmianie rozmiaru okna rośnie góra.
        boczny.setStretchFactor(0, 1)
        boczny.setStretchFactor(1, 0)
        boczny.setSizes([300, self._panel_ustawien.minimumSizeHint().height()])
        return boczny

    # Panele: wideo, wykres i zaślepki-------------------------------
    def _utworz_panel_wideo(self):
        # Wideo i pasek przewijania w jednej kolumnie: suwak jest pod obrazem
        self._wideo = VideoWidget()
        self._suwak = SeekBar()
        self._suwak.przewinieto.connect(self._przewin_do_klatki)
        panel = QWidget()
        uklad = QVBoxLayout(panel)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(self._wideo, 1)  # obraz dostaje całą wolną wysokość
        uklad.addWidget(self._suwak)
        return panel

    def _utworz_panel_katow(self):
        # Panel z kątami, SI i ostrzeżeniami. Odświeżamy go przy każdej klatce.
        self._panel = SidePanel()
        self._panel.wybrano_zdarzenie.connect(self._na_klik_ostrzezenie)
        return self._panel

    def _utworz_panel_ustawien(self):
        # Zapamiętujemy panel w self, żeby przy starcie pobrać z niego ustawienia początkowe
        self._panel_ustawien = SettingsPanel()
        self._panel_ustawien.ustawienia_zmienione.connect(self._na_ustawienia)
        return self._panel_ustawien

    def _utworz_panel_timeline(self):
        # Prawdziwy wykres. Zapamiętujemy go w self, żeby odświeżać go z bufora.
        self._timeline = TimelineWidget()
        self._timeline.kliknieto_czas.connect(self._na_klik_wykres)
        return self._timeline

    # ------------------------------------------------------------------
    # Pasek stanu: po lewej komunikaty, po prawej stały licznik (nazwa, fps, czas)
    def _utworz_pasek_stanu(self):
        # Pasek postępu i Anuluj są widoczne tylko podczas analizy
        self._pasek_postepu = QProgressBar()
        self._pasek_postepu.setFormat("Analiza: %v/%m klatek")
        self._pasek_postepu.setFixedWidth(240)
        self._pasek_postepu.setVisible(False)
        self._przycisk_anuluj = QPushButton("Anuluj")
        self._przycisk_anuluj.clicked.connect(self._anuluj_analize)
        self._przycisk_anuluj.setVisible(False)
        self._etykieta_czasu = QLabel("Czas: 0.0 s")
        # 'permanent' oznacza, że widżet nie znika razem z komunikatem
        self.statusBar().addPermanentWidget(self._pasek_postepu)
        self.statusBar().addPermanentWidget(self._przycisk_anuluj)
        self.statusBar().addPermanentWidget(self._etykieta_czasu)

    def _aktualizuj_etykiete(self):
        czas = f"{self._ostatni_czas:.1f}"
        if self._zywy and self._nagrywa:
            sekundy = int(time.perf_counter() - self._t_nagrania)
            tekst = f"<span style='color:#d32f2f;'>●</span> Na żywo • nagrywanie {sekundy // 60:02d}:{sekundy % 60:02d}"
        elif self._zywy:
            tekst = f"Na żywo | czas: {czas} s"
        elif self._dlugosc is None:
            tekst = f"Czas: {czas} s"
        else:
            tekst = f"{self._nazwa_pliku} | {self._fps:.0f} fps | {czas} / {self._dlugosc:.1f} s"
        if self._info_danych is not None:
            tekst = f"{self._opis_danych()} | {tekst}"  # źródło danych przed czasem
        self._etykieta_czasu.setText(tekst)

    def _opis_danych(self):
        """Tekst o źródle danych, np. „Dane: nazwa.csv (328 klatek), kąty z CSV, SI tymczasowe”."""
        info = self._info_danych
        if bezpieczny_odczyt(info, "typ") == "csv":
            tekst = f"Dane: {info['nazwa']} ({info['klatek']} klatek)"
            if info.get("ma_katy_i_si"):
                tekst += ", kąty z CSV, SI tymczasowe"
            else:
                tekst += ", tylko punkty szkieletu"  # bez kątów kółka stawów są szare
        else:
            tekst = "Dane: MediaPipe, kąty i SI tymczasowe"
        ostrzezenie = bezpieczny_odczyt(info, "ostrzezenie")
        if ostrzezenie:
            tekst += f" – uwaga: {ostrzezenie}"
        return tekst

    # Wątek workera-------------------------------------------------
    def _utworz_watek(self):
        # Worker działa w osobnym wątku, żeby analiza nie zamrażała okna
        self._watek = QThread()
        self._worker = AnalizaWorker()
        self._worker.moveToThread(self._watek)  # od tej chwili sloty workera działają w _watek
        self._watek.start()  # uruchamia pętlę zdarzeń wątku, która czeka na polecenia

        # GUI -> worker. Połączenia między wątkami działają kolejkowo, więc są bezpieczne.
        self.sygnal_otworz.connect(self._worker.open_source)
        self.sygnal_odtwarzanie.connect(self._worker.odtwarzaj)
        self.sygnal_reset.connect(self._worker.reset)
        self.sygnal_przewin.connect(self._worker.seek)
        self.sygnal_ustawienia.connect(self._worker.set_settings)
        self.sygnal_anuluj.connect(self._worker.anuluj)
        self.sygnal_zywy_start.connect(self._worker.start_zywy)
        self.sygnal_zywy_stop.connect(self._worker.stop_zywy)
        self.sygnal_nagrywanie_start.connect(self._worker.start_nagrywania)
        self.sygnal_nagrywanie_stop.connect(self._worker.stop_nagrywania)

        # worker -> GUI
        self._worker.source_opened.connect(self._na_zrodlo)
        self._worker.dane_zrodla.connect(self._na_dane_zrodla)
        self._worker.frame_processed.connect(self._na_klatke)
        self._worker.brak_wynikow.connect(self._na_brak_wynikow)
        self._worker.analiza_start.connect(self._na_analiza_start)
        self._worker.postep.connect(self._na_postep)
        self._worker.analiza_zakonczona.connect(self._na_analiza_zakonczona)
        self._worker.event_detected.connect(self._na_zdarzenie)
        self._worker.ocena_cwiczenia.connect(self._na_ocene)
        self._worker.wyniki_calego_filmu.connect(self._na_caly_film)
        self._worker.error.connect(self._na_blad)
        self._worker.finished.connect(self._na_koniec)
        self._worker.tryb_zywy.connect(self._na_tryb_zywy)
        self._worker.nagrywanie.connect(self._na_nagrywanie)
        self._worker.nagranie_zapisane.connect(self._na_nagranie_zapisane)

    # Akcje przycisków i przewijanie---------------------------
    def _otworz_plik(self):
        # Jeśli folderu data/ nie ma, dialog otworzy się w bieżącym folderze
        folder = str(DATA_DIR) if DATA_DIR.is_dir() else ""
        sciezka, _ = QFileDialog.getOpenFileName(
            self, "Wybierz plik wideo", folder, "Pliki wideo (*.mp4 *.avi *.mov);;Wszystkie pliki (*)"
        )
        if not sciezka:  # użytkownik kliknął Anuluj
            return
        self._otworz_sciezke(sciezka)

    def _otworz_sciezke(self, sciezka):
        """Wczytuje film do przeglądu: najpierw analiza całego filmu, potem odtwarzanie."""
        self._akcja_start.setChecked(False)  # nowy film zaczyna się w pauzie
        # Od tej chwili do końca analizy (albo błędu) kontrolki są zablokowane. Start wróci dopiero po analizie.
        self._film_gotowy = False
        self._zajete = True
        self._info_danych = None
        self._suwak.ustaw_zakres(None, None)  # suwak nieaktywny do potwierdzenia otwarcia
        self._wyczysc_wyniki()
        self._odswiez_blokady()
        self.sygnal_otworz.emit(sciezka)
        self.statusBar().showMessage(f"Otwieranie: {Path(sciezka).name}")

    def _przelacz_start_stop(self, wlaczony):
        self._akcja_start.setText("Stop" if wlaczony else "Start")  # napis zgodny ze stanem
        if wlaczony:
            if self._na_ostatniej_klatce():  # na końcu filmu Start zaczyna od początku
                self._reset_workera()
            self.statusBar().showMessage("Odtwarzanie")
        else:
            self.statusBar().showMessage("Pauza")
        self.sygnal_odtwarzanie.emit(wlaczony)

    def _na_ostatniej_klatce(self):
        """True, gdy stoimy na ostatniej klatce (także po dobiegnięciu końca filmu)."""
        return self._liczba_klatek is not None and self._biezaca_klatka >= self._liczba_klatek - 1

    def _przewin_do_klatki(self, numer):
        # W trakcie analizy wyniki są nieaktualne, więc przewijanie (suwak, wykres, lista) jest wyłączone
        if self._zajete or self._zywy:
            return
        self.sygnal_przewin.emit(numer)

    def _na_klik_ostrzezenie(self, zdarzenie):
        # Kliknięcie wpisu na liście: wyróżniamy pas na wykresie i przewijamy film do początku zdarzenia
        self._timeline.wyroznij_zdarzenie(zdarzenie)
        start = bezpieczny_odczyt(zdarzenie, "start")
        if start is None or not self._liczba_klatek or not self._fps:
            return
        self._przewin_do_klatki(czas_na_klatke(start, self._fps, self._liczba_klatek))

    def _na_klik_wykres(self, czas):
        # Kliknięcie na wykresie: czas -> numer klatki -> przewinięcie. Bez filmu nie ma dokąd przewijać.
        if not self._liczba_klatek or not self._fps:
            return
        self._przewin_do_klatki(czas_na_klatke(czas, self._fps, self._liczba_klatek))

    def _reset(self):
        self._akcja_start.setChecked(False)  # najpierw pauza
        self._reset_workera()
        self.statusBar().showMessage("Od nowa – naciśnij Start, aby odtworzyć")

    def _reset_workera(self):
        self._wyczysc_wyniki()
        self.sygnal_reset.emit()

    def _wyczysc_wyniki(self):
        self._wyniki.clear()
        self._wyniki_zmienione = False
        self._biezaca_klatka = 0
        self._ostatni_czas = 0.0
        self._timeline.set_data(np.array([]), np.array([]))
        self._timeline.ustaw_kursor(0.0)
        self._timeline.wyczysc_znaczniki()
        self._suwak.ustaw_klatke(0)
        self._wyczysc_zdarzenia()
        self._panel.wyczysc()
        self._panel_oceny.wyczysc()
        self._aktualizuj_etykiete()

    def _wyczysc_zdarzenia(self):
        # Zdarzenia znikają z bufora, wykresu i listy naraz (Reset, nowy plik, zmiana ustawień)
        self._zdarzenia.clear()
        self._timeline.wyczysc_zdarzenia()
        self._panel.wyczysc_zdarzenia()

    # Sloty GUI: uruchamiane w wątku okna, gdy worker wyśle sygnał-----------
    def _na_zrodlo(self, info):
        # Worker potwierdził otwarcie pliku. Zapamiętujemy dane i ustawiamy oś X na długość filmu.
        self._nazwa_pliku = Path(info["path"]).name
        self._fps = info["fps"]
        self._dlugosc = info["duration"]
        self._liczba_klatek = info["frame_count"]
        # Cały film ma się zmieścić w buforze, inaczej wykres straci początek przy długich filmach
        self._limit_wynikow = max(MAX_PUNKTOW, self._liczba_klatek)
        self._timeline.ustaw_zakres_czasu(self._dlugosc)
        self._suwak.ustaw_zakres(self._liczba_klatek, self._fps)
        self._film_gotowy = True
        self._odswiez_blokady()  # Start wraca, o ile analiza już nie trwa
        self._akcja_start.setToolTip("")
        self._aktualizuj_etykiete()

    def _na_dane_zrodla(self, info):
        # Nowe źródło kasuje stare wyniki; worker wyśle nowe zaraz potem
        self._info_danych = info
        self._wyniki.clear()
        self._wyniki_zmienione = True
        self._wyczysc_zdarzenia()
        ostrzezenie = bezpieczny_odczyt(info, "ostrzezenie")
        if ostrzezenie:
            self.statusBar().showMessage(f"Uwaga: {ostrzezenie}")
        self._aktualizuj_etykiete()

    def _na_klatke(self, ramka, wynik):
        self._ostatnia = (ramka, wynik)
        self._zapisz_klatke(wynik)
        if self._zywy:
            self._zywy_czeka = True  # rysuje timer _rysuj_zywa; starsza klatka czeka na nadpisanie
            return
        self._pokaz_klatke()
        # Panel boczny pokazuje kąty tej klatki od razu, także po przewinięciu w pauzie
        self._panel.pokaz_wynik(wynik)
        self._odswiez_pozycje()

    def _zapisz_klatke(self, wynik):
        numer = bezpieczny_odczyt(wynik, "frame_idx")
        if numer is not None:
            self._zapisz_wynik(numer, _lekki(wynik))
            self._biezaca_klatka = numer
        czas = bezpieczny_odczyt(wynik, "timestamp")
        if czas is not None:
            self._ostatni_czas = czas
            if self._zywy:
                self._usun_stare_wyniki(czas)

    def _pokaz_klatke(self):
        """Jedyne miejsce wyświetlania klatki: najpierw szkielet (na kopii), potem pokazanie."""
        if self._ostatnia is None:
            return  # jeszcze żadnej klatki nie było
        ramka, wynik = self._ostatnia
        lustro = self._zywy and self._akcja_lustro.isChecked()
        landmarks = bezpieczny_odczyt(wynik, "landmarks")
        if lustro:
            ramka = ramka[:, ::-1]  # odbicie tylko na ekranie: analiza i nagranie dostają oryginał
            landmarks = _lustrzane_punkty(landmarks)
        if self._pokaz_szkielet:
            kolory = kolory_stawow(bezpieczny_odczyt(wynik, "si"), self._analizowane, *self._progi)
            ramka = rysuj_szkielet(ramka, landmarks, kolory)
        self._wideo.show_frame(ramka)

    def _przelacz_szkielet(self, wlaczony):
        self._pokaz_szkielet = wlaczony
        self._pokaz_klatke()  # przerysowujemy bieżącą klatkę od razu, także w pauzie

    def _na_caly_film(self, wyniki):
        # Worker policzył cały film naraz. Wpisujemy wyniki do bufora tak jak klatki na żywo,
        # a wykres przerysuje się w najbliższym odświeżeniu (co 100 ms).
        for wynik in wyniki:
            numer = bezpieczny_odczyt(wynik, "frame_idx")
            if numer is not None:
                self._zapisz_wynik(numer, _lekki(wynik))
        self._wyniki_zmienione = True

    def _zapisz_wynik(self, numer, wynik):
        self._wyniki[numer] = wynik  # nadpisuje wpis, jeśli ta klatka już była
        self._wyniki_zmienione = True
        if len(self._wyniki) > self._limit_wynikow:
            # Usuwamy najstarszy wpis (pierwszy w kolejności dodawania), żeby pamięć nie rosła bez końca
            del self._wyniki[next(iter(self._wyniki))]

    def _usun_stare_wyniki(self, czas_teraz):
        # Na żywo bufor trzyma tylko okno wykresu. Wpisy są w kolejności klatek, więc usuwamy od początku
        granica = czas_teraz - OKNO_ZYWE_S
        while self._wyniki:
            najstarszy = next(iter(self._wyniki))
            czas = self._wyniki[najstarszy]["timestamp"]
            if czas is None or czas >= granica:
                break
            del self._wyniki[najstarszy]

    def _odswiez_pozycje(self):
        # Kursor na wykresie, suwak i licznik czasu idą za bieżącą klatką
        self._timeline.ustaw_kursor(self._ostatni_czas)
        self._suwak.ustaw_klatke(self._biezaca_klatka)
        self._aktualizuj_etykiete()

    def _na_ustawienia(self, ustawienia):
        # Jedno miejsce na zmianę ustawień: wykres, panel boczny i worker dostają to samo.
        # Zdarzenia z poprzednich progów przestają być prawdziwe, więc je kasujemy.
        self._wyczysc_zdarzenia()
        progi = ustawienia["thresholds"]
        self._timeline.set_thresholds(progi["warning"], progi["alarm"])
        self._panel.ustaw_progi(progi["warning"], progi["alarm"])
        stawy = list(ustawienia["joints"])
        # Na żywo zmiana stawów zmienia średnią tylko od tej chwili: zaznaczamy to na wykresie
        if self._zywy and stawy != self._analizowane:
            self._timeline.dodaj_znacznik_zmiany(self._ostatni_czas, "zmiana stawów")
        # Kolory kółek zależą od progów i wybranych stawów, więc zapamiętujemy je i przerysowujemy klatkę
        self._analizowane = stawy
        self._progi = (progi["warning"], progi["alarm"])
        self._pokaz_klatke()
        self._timeline.ustaw_opis_stawow(stawy)
        # Średnią SI i zdarzenia przelicza worker i sam wysyła nowy wynik, więc bufor tu nie jest czyszczony
        self._panel.ustaw_stawy(stawy)
        self.sygnal_ustawienia.emit(ustawienia)

    def _na_ocene(self, ocena):
        # Ocena przychodzi z workera po każdym przeliczeniu części lekkiej (też po zmianie ćwiczenia)
        self._panel_oceny.pokaz(ocena)

    def _na_brak_wynikow(self):
        self.statusBar().showMessage("Brak wyników dla tej klatki – Reset uruchomi analizę od nowa")

    def _na_zdarzenie(self, zdarzenie):
        staw = bezpieczny_odczyt(zdarzenie, "joint")
        start = bezpieczny_odczyt(zdarzenie, "start")
        if start is None:
            return  # bez czasu startu nie ma gdzie narysować pasa
        # Zaokrąglamy start, żeby ten sam czas z kolejnych przebiegów dał ten sam klucz
        klucz = (staw, round(start, 3))
        if klucz in self._zdarzenia:
            return  # to samo zdarzenie już mamy, np. po przewinięciu do tyłu i ponownym odtworzeniu
        self._zdarzenia[klucz] = zdarzenie
        self._timeline.dodaj_zdarzenie(zdarzenie)
        self._panel.dodaj_zdarzenie(zdarzenie)
        self.statusBar().showMessage(f"Zdarzenie: {staw} ({bezpieczny_odczyt(zdarzenie, 'level')})")

    def _na_blad(self, tekst):
        self._akcja_start.setChecked(False)  # zatrzymujemy odtwarzanie; ustawia to też komunikat „Pauza”
        # Błąd kończy też otwieranie i analizę, więc odblokowujemy kontrolki
        self._zajete = False
        self._ukryj_postep()
        self._odswiez_blokady()
        self.statusBar().showMessage(f"Błąd: {tekst}")  # komunikat błędu wysyłamy na końcu, żeby go nie nadpisało

    # Blokady kontrolek i analiza całego filmu---------------------------
    def _odswiez_blokady(self):
        """Jedno miejsce, które włącza i wyłącza kontrolki: zależą od tego, czy film gotowy i czy trwa analiza."""
        gotowe = self._film_gotowy and not self._zajete and not self._zywy
        self._akcja_start.setEnabled(gotowe)
        self._suwak.setEnabled(gotowe)
        self._akcja_reset.setEnabled(not self._zajete and not self._zywy)
        self._akcja_otworz.setEnabled(not self._zywy)
        self._akcja_nagrywaj.setEnabled(self._zywy)
        self._panel_ustawien.setEnabled(not self._zajete)

    def _na_analiza_start(self, razem):
        # Worker zaczął analizę całego filmu. Stare wyniki są nieaktualne, więc je czyścimy.
        self._zajete = True
        self._akcja_start.setChecked(False)  # w trakcie analizy film nie gra
        self._wyczysc_wyniki()
        self._pasek_postepu.setMaximum(razem)
        self._pasek_postepu.setValue(0)
        self._pasek_postepu.setVisible(True)
        self._przycisk_anuluj.setEnabled(True)
        self._przycisk_anuluj.setVisible(True)
        self._odswiez_blokady()
        self.statusBar().showMessage("Analiza całego filmu…")

    def _na_postep(self, numer):
        self._pasek_postepu.setValue(numer)

    def _na_analiza_zakonczona(self, dokonczona):
        self._zajete = False
        self._ukryj_postep()
        self._odswiez_blokady()
        if dokonczona:
            self.statusBar().showMessage("Analiza gotowa – Start odtworzy film, zmiana progów działa od razu")
        else:
            self.statusBar().showMessage("Analiza anulowana – Reset uruchomi ją od nowa")

    def _anuluj_analize(self):
        self._przycisk_anuluj.setEnabled(False)  # drugi klik nic by nie zmienił
        self.sygnal_anuluj.emit()

    def _ukryj_postep(self):
        self._pasek_postepu.setVisible(False)
        self._przycisk_anuluj.setVisible(False)

    def _na_koniec(self):
        # Film dobiegł końca: zostajemy na ostatniej klatce, a przycisk wraca do „Start”
        self._akcja_start.setChecked(False)
        self.statusBar().showMessage("Koniec nagrania – Start odtworzy od początku")

    # Podgląd na żywo---------------------------------------------------
    def _klik_kamera(self, wlaczona):
        if not wlaczona:
            self.sygnal_zywy_stop.emit()
            return
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            # Shift + klik: plik wideo jako udawana kamera (testy bez kamery)
            folder = str(DATA_DIR) if DATA_DIR.is_dir() else ""
            sciezka, _ = QFileDialog.getOpenFileName(
                self, "Wybierz plik wideo (udawana kamera)", folder, "Pliki wideo (*.mp4 *.avi *.mov);;Wszystkie pliki (*)"
            )
            if not sciezka:
                self._akcja_kamera.setChecked(False)
                return
            zrodlo = sciezka
        else:
            zrodlo = self._panel_ustawien.numer_kamery()
        # Blokady od razu, zanim worker potwierdzi start
        self._zywy = True
        self._akcja_start.setChecked(False)
        self._film_gotowy = False
        self._info_danych = None
        self._suwak.ustaw_zakres(None, None)
        self._dlugosc = None  # z poprzedniego pliku już nieaktualne
        self._liczba_klatek = None
        self._fps = None
        self._timeline.ustaw_zakres_czasu(None)
        self._akcja_lustro.setChecked(True)
        self._wyczysc_wyniki()
        self._odswiez_blokady()
        self.statusBar().showMessage("Uruchamianie podglądu…")
        self.sygnal_zywy_start.emit(zrodlo)

    def _na_tryb_zywy(self, wlaczony):
        # Worker potwierdza start albo koniec podglądu (także po błędzie)
        self._zywy = wlaczony
        if not wlaczony:
            self._nagrywa = False  # worker zamknął nagranie przed tym sygnałem
        self._akcja_kamera.setChecked(wlaczony)  # programowo: nie wysyła triggered, więc bez pętli
        if wlaczony:
            self._timer_rysowania.start()
            self.statusBar().showMessage("Na żywo – podgląd z kamery")
        else:
            self._timer_rysowania.stop()
            self._zywy_czeka = False
            self.statusBar().showMessage("Podgląd zatrzymany")
        self._odswiez_blokady()

    def _klik_nagrywaj(self, wlaczone):
        if wlaczone:
            self.sygnal_nagrywanie_start.emit()
        else:
            self.sygnal_nagrywanie_stop.emit()

    def _na_nagrywanie(self, wlaczone):
        # Worker potwierdza start albo koniec nagrywania (także po błędzie)
        self._nagrywa = wlaczone
        self._akcja_nagrywaj.setChecked(wlaczone)
        if wlaczone:
            self._t_nagrania = time.perf_counter()
        self._aktualizuj_etykiete()

    def _na_nagranie_zapisane(self, sciezka):
        nazwa = Path(sciezka).name
        self.statusBar().showMessage(f"Zapisano: {nazwa}")
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Nagranie zapisane")
        pytanie.setText(f"Otworzyć nagranie do analizy?\n\n{nazwa}")
        tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.exec()
        if pytanie.clickedButton() is not tak:
            return
        if self._zywy:
            self.sygnal_zywy_stop.emit()  # podgląd wyłączamy przed otwarciem; worker zrobi to w kolejności
        self._otworz_sciezke(sciezka)

    def _rysuj_zywa(self):
        # Rysujemy najnowszą klatkę co ok. 16 ms. Starsze klatki są nadpisywane, więc obraz nie narasta
        if not self._zywy_czeka or self._ostatnia is None:
            return
        self._zywy_czeka = False
        _, wynik = self._ostatnia
        self._pokaz_klatke()
        self._panel.pokaz_wynik(wynik)
        self._odswiez_pozycje()

    # Odświeżanie wykresu: QTimer co 100 ms, a nie przy każdej klatce------------------
    def _utworz_odswiezanie(self):
        self._odswiezanie = QTimer(self)  # rodzicem jest okno, więc timer działa w wątku GUI
        self._odswiezanie.setInterval(100)  # 10 razy na sekundę
        self._odswiezanie.timeout.connect(self._odswiez_timeline)
        self._odswiezanie.start()

        self._timer_rysowania = QTimer(self)  # rysowanie podglądu na żywo, ok. 60 razy na sekundę
        self._timer_rysowania.setInterval(16)
        self._timer_rysowania.timeout.connect(self._rysuj_zywa)

    def _odswiez_timeline(self):
        # Przerysowujemy wykres tylko wtedy, gdy doszły nowe wyniki (nie co 100 ms bez powodu)
        if self._wyniki_zmienione:
            self._wyniki_zmienione = False
            czasy, si = self._dane_wykresu()
            self._timeline.set_data(czasy, si)
        if self._zywy:
            self._timeline.ustaw_okno_czasu(self._ostatni_czas, OKNO_ZYWE_S)
        self._aktualizuj_etykiete()

    def _dane_wykresu(self):
        """Bufor → dwie tablice (czas, SI). Dziury między klatkami zamienia na NaN (przerwa w linii)."""
        czasy = []
        si_wartosci = []
        poprzedni_numer = None
        # Sortujemy po numerze klatki, a nie po kolejności dodania do słownika (po przewinięciu się różnią)
        for numer in sorted(self._wyniki):
            wynik = self._wyniki[numer]
            czas = bezpieczny_odczyt(wynik, "timestamp")
            if czas is None:
                continue  # bez czasu nie ma gdzie wstawić punktu na wykresie
            if poprzedni_numer is not None and numer - poprzedni_numer > 1:
                # Brakuje klatek między poprzednim a tym punktem: przerwa w linii
                czasy.append(czas)
                si_wartosci.append(np.nan)
            si = bezpieczny_odczyt(wynik, "si", "total")
            czasy.append(czas)
            si_wartosci.append(np.nan if si is None else si)  # NaN też zostawia lukę w wykresie
            poprzedni_numer = numer
        return np.array(czasy, dtype=float), np.array(si_wartosci, dtype=float)

    # Zamykanie okna------------------------------------------------
    def closeEvent(self, event):
        # 1) zwalniamy plik wideo w wątku workera i czekamy, aż to zrobi
        QMetaObject.invokeMethod(self._worker, "zamknij", Qt.ConnectionType.BlockingQueuedConnection)
        # 2) kończymy pętlę zdarzeń wątku i czekamy, aż wątek naprawdę się zakończy
        self._watek.quit()
        self._watek.wait()
        super().closeEvent(event)
