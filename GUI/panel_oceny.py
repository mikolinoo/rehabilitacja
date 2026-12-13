"""Panel „Ocena ćwiczenia”: pokazuje wynik olaf/InzRehb3.py (ocen_zgodnosc_cwiczenia). Tylko wyświetla."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from GUI.kolory import KOLORY, POZIOM_ALARM, POZIOM_BRAK, POZIOM_OK
from GUI.side_panel import BRAK, NAZWY_STAWOW, formatuj

NAGLOWKI = ["Strona", "Widoczne", "Najmniejszy kąt", "Największy kąt", "Zakres", "Zgięcie", "Wyprost"]
ZNAK_SPELNIONEGO = "✓"
ZNAK_NIESPELNIONEGO = "✗"


class PanelOceny(QWidget):
    """Wyświetla ocenę ćwiczenia (słownik z ocen_cwiczenie)."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self._werdykt = QLabel()
        self._werdykt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._podtytul = QLabel()
        self._podtytul.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._podtytul.setWordWrap(True)

        self._lsi = QLabel()
        self._lsi.setStyleSheet("font-size: 14px; font-weight: bold; padding: 4px;")

        self._tabela = QTableWidget(2, len(NAGLOWKI))  # wiersze: lewa i prawa strona
        self._tabela.setHorizontalHeaderLabels(NAGLOWKI)
        self._tabela.verticalHeader().setVisible(False)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._tabela.setFixedHeight(36 + 26 * 2 + 4)

        self._cele = QLabel()
        self._cele.setWordWrap(True)

        self._odchylenia = QLabel()
        self._odchylenia.setWordWrap(True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._werdykt)
        uklad.addWidget(self._podtytul)
        uklad.addWidget(self._lsi)
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._cele)
        uklad.addWidget(self._odchylenia)
        uklad.addStretch(1)

        self.wyczysc()

    # ------------------------------------------------------------------
    # Metody publiczne – wywoływane przez MainWindow
    # ------------------------------------------------------------------
    def pokaz(self, ocena):
        """Wyświetla ocenę. ocena to słownik z ocen_cwiczenie, albo None (brak wyniku)."""
        if not ocena or not ocena.get("dostepna"):
            powod = (ocena or {}).get("powod") or "Brak oceny – otwórz film i poczekaj na koniec analizy"
            self._ustaw_werdykt("—", POZIOM_BRAK)
            self._podtytul.setText(powod)
            self._ukryj_szczegoly(True)
            return

        self._ukryj_szczegoly(False)
        zgodne = ocena["zgodne"]
        self._ustaw_werdykt("ZGODNE" if zgodne else "NIEZGODNE", POZIOM_OK if zgodne else POZIOM_ALARM)
        self._podtytul.setText(ocena["opis"])

        lsi = ocena["lsi"]
        if lsi is None:
            self._lsi.setText("Symetria ruchu (LSI): brak")
        else:
            prog = ocena["cele"]["min_lsi_proc"]
            self._lsi.setText(f"Symetria ruchu (LSI): {formatuj(lsi, 0)} %   (trzeba ≥ {formatuj(prog, 0)} %)")

        self._wypelnij_tabele(ocena["strony"])
        cele = ocena["cele"]
        self._cele.setText(
            f"Cele: zgięcie do {formatuj(cele['max_kat_zgiecia'], 0)}°, wyprost od {formatuj(cele['min_kat_wyprostu'], 0)}°, "
            f"widoczne min. {formatuj(cele['min_widocznosc_proc'], 0)} % klatek"
        )

        if ocena["odchylenia"]:
            self._odchylenia.setText("Odchylenia:\n" + "\n".join(f"• {tekst}" for tekst in ocena["odchylenia"]))
        else:
            self._odchylenia.setText("Brak odchyleń.")

    def wyczysc(self):
        """Powrót do stanu bez oceny. Używamy przy Reset i przy otwarciu nowego pliku."""
        self.pokaz(None)

    # ------------------------------------------------------------------
    # Pomocnicze
    # ------------------------------------------------------------------
    def _ustaw_werdykt(self, tekst, poziom):
        tlo, tekst_kolor = KOLORY[poziom]
        self._werdykt.setText(tekst)
        self._werdykt.setStyleSheet(
            f"background-color: {tlo}; color: {tekst_kolor}; font-size: 22px; font-weight: bold; padding: 10px;"
        )

    def _ukryj_szczegoly(self, ukryj):
        """Gdy ocena niedostępna, zostają tylko werdykt i powód."""
        for widzet in (self._lsi, self._tabela, self._cele, self._odchylenia):
            widzet.setVisible(not ukryj)

    def _wypelnij_tabele(self, strony):
        for wiersz, dane in enumerate(strony):
            nazwa = f"{NAZWY_STAWOW.get(dane['staw'], dane['staw'])} {dane['strona']}"
            self._ustaw_komorke(wiersz, 0, nazwa)
            self._ustaw_komorke(wiersz, 1, f"{dane['widocznosc_proc']:.0f} %")
            self._ustaw_komorke(wiersz, 2, _stopnie(dane["min"]))
            self._ustaw_komorke(wiersz, 3, _stopnie(dane["max"]))
            self._ustaw_komorke(wiersz, 4, _stopnie(dane["rom"]))
            self._ustaw_komorke(wiersz, 5, _znak(dane["zgiecie_ok"]))
            self._ustaw_komorke(wiersz, 6, _znak(dane["wyprost_ok"]))

    def _ustaw_komorke(self, wiersz, kolumna, tekst):
        komorka = QTableWidgetItem(tekst)
        komorka.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tabela.setItem(wiersz, kolumna, komorka)


def _stopnie(wartosc):
    """Kąt w stopniach albo „—”, gdy brak."""
    return BRAK if wartosc is None else f"{formatuj(wartosc, 1)}°"


def _znak(spelniony):
    """✓ / ✗ dla spełnionego celu, „—” gdy strona nie była widoczna."""
    if spelniony is None:
        return BRAK
    return ZNAK_SPELNIONEGO if spelniony else ZNAK_NIESPELNIONEGO
