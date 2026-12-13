"""Potoki analizy: skąd biorą się wyniki klatek.

Każdy potok ma: analizuj_klatke (wynik jednej klatki) i przelicz_lekkie (średnia SI i zdarzenia).
Wybór potoku: wybierz_potok.
"""

from abc import ABC, abstractmethod
from pathlib import Path

from GUI.adapter_csv import BladCsv, wczytaj_csv_landmarks
from GUI.gui_data_format import DEFAULT_JOINTS
from GUI.kolory import PROG_ALARMU_DOMYSLNY, PROG_OSTRZEZENIA_DOMYSLNY
from GUI.ocena_cwiczenia import DOMYSLNE_CWICZENIE, ocen_cwiczenie

# Kod analizy osoby 1 (MediaPipe). Bez biblioteki analiza zgłasza błąd przy starcie.
try:
    from olaf.InzRehb3 import AnalizatorPozy

    BLAD_IMPORTU_MEDIAPIPE = None
except ImportError as _blad:
    AnalizatorPozy = None
    BLAD_IMPORTU_MEDIAPIPE = str(_blad)

MIN_CZAS_ZDARZENIA_S = 0.3  # krótsze zdarzenia pomijamy

class PotokBazowy(ABC):
    """Interfejs potoku: metody, które musi mieć każda wersja analizy.

    analizuj_klatke dostaje kolejne klatki w kolejności, raz na klatkę (tylko w analizie całego filmu).
    Potok może mieć stan (np. filtr wygładzający, licznik czasu), więc rozpocznij() go zeruje przed
    nową analizą, a zakoncz() zwalnia zasoby.
    """

    @abstractmethod
    def opis_zrodla(self):
        """Słownik dla paska stanu: typ, nazwa, klatek, ma_katy_i_si."""

    @abstractmethod
    def analizuj_klatke(self, klatka, frame_idx, czas_s):
        """Wynik jednej klatki w formacie GUI (docs/format_danych_gui.md)."""

    @abstractmethod
    def przelicz_lekkie(self, wyniki, ustawienia):
        """Średnia SI, zdarzenia i ocena ćwiczenia z wyników całego filmu. Zwraca (wyniki, zdarzenia, ocena).

        Ustawia si["total"] w przekazanych (zapamiętanych) wynikach. Zwrócone wyniki to osobne kopie do wykresu.
        """

    def rozpocznij(self):
        """Wołane przed każdą nową analizą filmu. Domyślnie nic nie robi."""

    def zakoncz(self):
        """Wołane, gdy potok przestaje być potrzebny (nowy plik, zamknięcie okna). Domyślnie nic nie robi."""


def katy_po_stronach(wartosci):
    """Kąty stron osobno: {"left_elbow": kąt albo None, ...}. Kąt 0 albo brak to None (konwencja CSV)."""
    return {klucz: None if kat is None or kat == 0 else kat for klucz, kat in wartosci.items()}


def katy_w_formacie_gui(wartosci):
    """Kąty w formacie GUI: {staw: {"L": ..., "R": ...}}.

    wartosci: {"left_elbow": kąt albo None, ...}. Wspólne dla CSV i MediaPipe.
    Kąt 0 albo brak to brak wyniku. Staw bez jednej ze stron jest w całości None,
    żeby nie liczyć SI z połowy danych.
    """
    katy = {}
    for staw in DEFAULT_JOINTS:
        strony = {}
        for strona_csv, strona in (("left", "L"), ("right", "R")):
            kat = wartosci.get(f"{strona_csv}_{staw}")
            if kat is None or kat == 0:
                break
            strony[strona] = kat
        katy[staw] = strony if len(strony) == 2 else None
    return katy


def wynik_gui(frame_idx, timestamp, surowy):
    """Wynik klatki w formacie GUI z surowych kątów i punktów (MediaPipe albo CSV).

    angles_sides: kąty każdej strony osobno (do oceny ćwiczenia, bo ta liczy widoczność po stronie).
    """
    strony = katy_po_stronach(surowy["angles"])
    katy = katy_w_formacie_gui(strony)
    return {
        "frame_idx": frame_idx,
        "timestamp": timestamp,
        "angles": katy,
        "angles_sides": strony,
        "si": si_tymczasowe(katy),
        "landmarks": surowy["landmarks"],
    }


class PotokCsv(PotokBazowy):
    """Punkty i kąty z CSV. SI liczy si_tymczasowe."""

    def __init__(self, dane, nazwa):
        self._dane = {numer: wynik_gui(numer, surowy["timestamp"], surowy) for numer, surowy in dane.items()}
        self._nazwa = nazwa

    def opis_zrodla(self):
        return {"typ": "csv", "nazwa": self._nazwa, "klatek": len(self._dane), "ma_katy_i_si": True}

    def analizuj_klatke(self, klatka, frame_idx, czas_s):
        wiersz = self._dane.get(frame_idx)
        if wiersz is None:
            return {"frame_idx": frame_idx, "timestamp": round(czas_s, 3), "angles": None, "si": None, "landmarks": None}
        return dict(wiersz)

    def przelicz_lekkie(self, wyniki, ustawienia):
        return przelicz_czesc_lekka(wyniki, ustawienia)


class PotokAnaliza(PotokBazowy):
    """Film liczony przez MediaPipe (kod osoby 1). Analizator powstaje w rozpocznij(), a zamyka się w zakoncz()."""

    def __init__(self):
        self._analizator = None

    def opis_zrodla(self):
        return {"typ": "mediapipe", "nazwa": None, "klatek": None, "ma_katy_i_si": True}

    def rozpocznij(self):
        if AnalizatorPozy is None:
            raise RuntimeError(f"brak MediaPipe ({BLAD_IMPORTU_MEDIAPIPE})")
        # Nowa analiza = nowy analizator, bo MediaPipe w trybie VIDEO wymaga rosnących znaczników czasu
        self.zakoncz()
        self._analizator = AnalizatorPozy()

    def zakoncz(self):
        if self._analizator is not None:
            self._analizator.zamknij()
            self._analizator = None

    def analizuj_klatke(self, klatka, frame_idx, czas_s):
        # Ten sam czas w ms co w CSV osoby 1: int((numer / fps) * 1000)
        surowy = self._analizator.przetworz_klatke(klatka, int(czas_s * 1000))
        return wynik_gui(frame_idx, round(czas_s, 3), surowy)

    def przelicz_lekkie(self, wyniki, ustawienia):
        return przelicz_czesc_lekka(wyniki, ustawienia)


# Część lekka: funkcje wspólne
def analizowane_stawy(ustawienia):
    """Wybrane stawy; bez ustawień wszystkie."""
    return list(ustawienia.get("joints", DEFAULT_JOINTS))


def progi(ustawienia):
    """(uwaga, alarm) z ustawień albo wartości domyślne."""
    wartosci = ustawienia.get("thresholds") or {}
    return wartosci.get("warning", PROG_OSTRZEZENIA_DOMYSLNY), wartosci.get("alarm", PROG_ALARMU_DOMYSLNY)


def srednia_si(si, stawy):
    """Średnia SI z wybranych stawów, które mają wartość; None gdy żaden."""
    si = si or {}
    wartosci = [si[staw] for staw in DEFAULT_JOINTS if staw in stawy and si.get(staw) is not None]
    return sum(wartosci) / len(wartosci) if wartosci else None


def si_tymczasowe(katy):
    """SI = |L−R| / (0.5·(L+R)) · 100 dla każdego stawu; total to średnia z tych, które są.

    TYMCZASOWE: prosty wzór, żeby wykres i zdarzenia działały na prawdziwych kątach.
    Do zastąpienia kodem analizy symetrii zespołu (osoba 2).
    katy: {staw: {"L": kąt, "R": kąt} albo None}. Zwraca {staw: SI albo None, "total": średnia albo None}.
    """
    si = {}
    dostepne = []
    for staw in DEFAULT_JOINTS:
        dane = (katy or {}).get(staw)
        if dane is None:
            si[staw] = None
            continue
        l, r = dane["L"], dane["R"]
        srednia = 0.5 * (l + r)
        if srednia <= 0:
            si[staw] = None
            continue
        wartosc = abs(l - r) / srednia * 100.0
        si[staw] = wartosc
        dostepne.append(wartosc)
    si["total"] = sum(dostepne) / len(dostepne) if dostepne else None
    return si


def przelicz_czesc_lekka(wyniki, ustawienia):
    """Średnia SI, zdarzenia i ocena ćwiczenia dla całego filmu. Wspólne dla MediaPipe i CSV.

    Zapisuje si["total"] w przekazanych wynikach (żeby odtwarzanie czytało aktualną wartość),
    a zwraca osobne lekkie kopie dla wykresu. Ocena bierze ćwiczenie z ustawienia "exercise".
    Zwraca (wyniki, zdarzenia, ocena).
    """
    stawy = analizowane_stawy(ustawienia)
    warning, alarm = progi(ustawienia)
    przeliczone = []
    for wynik in wyniki:
        if wynik["si"] is not None:
            wynik["si"]["total"] = srednia_si(wynik["si"], stawy)
        si = dict(wynik["si"] or {})
        si["total"] = srednia_si(wynik["si"], stawy)
        przeliczone.append({"frame_idx": wynik["frame_idx"], "timestamp": wynik["timestamp"], "si": si})
    zdarzenia = wykryj_zdarzenia(przeliczone, stawy, warning, alarm)
    ocena = ocen_cwiczenie(wyniki, ustawienia.get("exercise", DOMYSLNE_CWICZENIE))
    return przeliczone, zdarzenia, ocena


def wykryj_zdarzenia(wyniki, stawy, warning, alarm):
    """Zdarzenia dla każdego stawu: start przy progu uwagi, koniec pod progiem."""
    zdarzenia = []
    otwarte = {}  # staw → zdarzenie, które trwa
    ostatni_czas = None
    for wynik in wyniki:
        czas = wynik["timestamp"]
        ostatni_czas = czas
        si = wynik["si"] or {}
        for staw in stawy:
            wartosc = si.get(staw)
            if wartosc is None:
                continue
            if staw in otwarte:
                zdarzenie = otwarte[staw]
                zdarzenie["si_max"] = max(zdarzenie["si_max"], wartosc)
                if wartosc < warning:
                    del otwarte[staw]
                    _dodaj_jesli_dlugie(zdarzenia, staw, zdarzenie, czas, alarm)
            elif wartosc >= warning:
                otwarte[staw] = {"start": czas, "si_max": wartosc}
    for staw, zdarzenie in otwarte.items():  # zdarzenia trwające do końca filmu
        _dodaj_jesli_dlugie(zdarzenia, staw, zdarzenie, ostatni_czas, alarm)
    return zdarzenia


def _dodaj_jesli_dlugie(zdarzenia, staw, zdarzenie, koniec, alarm):
    """Dopisuje zdarzenie, jeśli trwało dość długo."""
    if koniec - zdarzenie["start"] < MIN_CZAS_ZDARZENIA_S:
        return
    zdarzenia.append(
        {
            "start": round(zdarzenie["start"], 3),
            "end": round(koniec, 3),
            "joint": staw,
            "level": "alarm" if zdarzenie["si_max"] >= alarm else "warning",
            "si_max": round(zdarzenie["si_max"], 1),
        }
    )


def wybierz_potok(sciezka_filmu):
    """Wybiera potok: CSV o tej samej nazwie obok filmu → PotokCsv, brak → PotokAnaliza (MediaPipe)."""
    kandydat = Path(sciezka_filmu).with_suffix(".csv")
    if not kandydat.is_file():
        return PotokAnaliza()
    nazwa = kandydat.name
    try:
        dane = wczytaj_csv_landmarks(kandydat)
    except BladCsv as blad:
        raise BladCsv(f"nie wczytano {nazwa}: {blad}") from blad
    return PotokCsv(dane, nazwa)
