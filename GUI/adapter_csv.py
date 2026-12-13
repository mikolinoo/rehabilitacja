"""Adapter: plik CSV z punktami szkieletu → surowe dane klatek.

Surowe dane mają ten sam kształt co wynik MediaPipe (kąty i punkty). Zamianę na format GUI robi potok.

Format: punkty (frame, time_s, {punkt}_x, {punkt}_y) i kąty z kolumn {staw}_kat_smooth.
Plik bez kolumn kątów jest błędem.
Opis kolumn i formatu: docs/format_danych_gui.md.
"""

import csv

# Nazwy punktów jak w docs/format_danych_gui.md. W CSV są jako kolumny {nazwa}_x i {nazwa}_y.
NAZWY_PUNKTOW = (
    "left_shoulder",
    "right_shoulder",
    "left_elbow",
    "right_elbow",
    "left_wrist",
    "right_wrist",
    "left_hip",
    "right_hip",
    "left_knee",
    "right_knee",
    "left_ankle",
    "right_ankle",
)
KOLUMNY_WYMAGANE = ("frame", "time_s") + tuple(f"{nazwa}_{os}" for nazwa in NAZWY_PUNKTOW for os in ("x", "y"))

# Stawy z kątów. Nazwy jak w DEFAULT_JOINTS w GUI/gui_data_format.py.
STAWY_KATOW = ("elbow", "shoulder", "hip", "knee")
KOLUMNY_KATOW = tuple(f"{strona}_{staw}_kat_smooth" for staw in STAWY_KATOW for strona in ("left", "right"))


class BladCsv(ValueError):
    """Plik CSV nie pasuje do oczekiwanego formatu. Komunikat trafia do paska stanu."""

def wczytaj_csv_landmarks(sciezka):
    """Czyta CSV → {numer klatki: wynik w formacie GUI}. Błędy jako BladCsv z numerem wiersza."""
    try:
        plik = open(sciezka, newline="", encoding="utf-8-sig")  # utf-8-sig zjada ewentualny znacznik BOM
    except OSError as blad:
        raise BladCsv(f"nie można otworzyć pliku: {blad}") from blad

    wyniki = {}
    with plik:
        czytnik = csv.DictReader(plik)  # każdy wiersz to słownik: nazwa kolumny → tekst komórki
        naglowki = czytnik.fieldnames or []
        wymagane = KOLUMNY_WYMAGANE + KOLUMNY_KATOW
        brak = [kolumna for kolumna in wymagane if kolumna not in naglowki]
        if brak:
            raise BladCsv(f"w pliku brakuje kolumn: {', '.join(brak)}")

        for wiersz in czytnik:
            # line_num to numer fizycznej linii w pliku (pusta linia też się liczy), więc komunikat wskaże właściwe miejsce
            numer_wiersza = czytnik.line_num
            # DictReader wrzuca wartości ponad nagłówek pod klucz None (jako listę), a brakujące daje None
            nadmiar = wiersz.pop(None, None) or []
            if all(_pusta(tekst) for tekst in [*wiersz.values(), *nadmiar]):
                continue  # pusty wiersz (same przecinki albo pusta linia) nic nie wnosi
            if nadmiar or any(tekst is None for tekst in wiersz.values()):
                raise BladCsv(f"wiersz {numer_wiersza} ma inną liczbę kolumn niż nagłówek")
            wynik = _wiersz_na_wynik(wiersz, numer_wiersza)
            numer = wynik["frame_idx"]
            if numer in wyniki:
                raise BladCsv(f"wiersz {numer_wiersza}: numer klatki {numer} powtarza się")
            wyniki[numer] = wynik

    if not wyniki:
        raise BladCsv("plik nie zawiera żadnych wierszy z danymi")
    return wyniki

def _wiersz_na_wynik(wiersz, numer_wiersza):
    """Zamienia jeden wiersz CSV na surowe dane klatki."""
    numer = int(_liczba(wiersz["frame"], "frame", numer_wiersza))
    czas = _liczba(wiersz["time_s"], "time_s", numer_wiersza)

    landmarks = {}
    for nazwa in NAZWY_PUNKTOW:
        x = _komorka(wiersz[f"{nazwa}_x"])
        y = _komorka(wiersz[f"{nazwa}_y"])
        if x is None and y is None:
            continue  # punktu nie ma w tej klatce
        if x is None or y is None:
            # Połowa pary to uszkodzenie, a nie brak punktu, więc zgłaszamy błąd
            raise BladCsv(f"wiersz {numer_wiersza}: punkt {nazwa} ma tylko jedną współrzędną")
        x = _liczba(x, f"{nazwa}_x", numer_wiersza)
        y = _liczba(y, f"{nazwa}_y", numer_wiersza)
        if x == 0 and y == 0:
            # Konwencja osoby 1 (olaf/InzRehb2.py): odrzucony punkt zapisany jako "0","0".
            # (0, 0) to lewy górny róg obrazu, więc to brak punktu, a nie prawdziwa pozycja.
            continue
        # Trzeci element to visibility. Zapis nie ma pewności punktu, więc None (GUI rysuje wtedy punkt)
        landmarks[nazwa] = (x, y, None)

    return {
        "frame_idx": numer,
        "timestamp": czas,  # czas z zegara kamery, nie z numeru klatki (odstępy są nierówne)
        "angles": _katy_z_wiersza(wiersz, numer_wiersza),
        "landmarks": landmarks or None,  # cały wiersz bez punktów = brak osoby w kadrze
    }

def _katy_z_wiersza(wiersz, numer_wiersza):
    """Kąty z wiersza CSV: {"left_elbow": kąt albo None, ...}."""
    wartosci = {}
    for staw in STAWY_KATOW:
        for strona_csv in ("left", "right"):
            kolumna = f"{strona_csv}_{staw}_kat_smooth"
            tekst = _komorka(wiersz[kolumna])
            wartosci[f"{strona_csv}_{staw}"] = None if tekst is None else _liczba(tekst, kolumna, numer_wiersza)
    return wartosci


def _pusta(tekst):
    """True dla komórki pustej albo brakującej (None)."""
    return tekst is None or tekst.strip() == ""

def _komorka(tekst):
    """Tekst komórki bez spacji. Pusta komórka daje None."""
    tekst = tekst.strip()
    return tekst if tekst else None

def _liczba(tekst, kolumna, numer_wiersza):
    """Zamienia tekst na liczbę. Pusta albo nieliczbowa komórka to czytelny BladCsv."""
    wartosc = _komorka(tekst)
    if wartosc is None:
        raise BladCsv(f"wiersz {numer_wiersza}: kolumna {kolumna} jest pusta")
    try:
        return float(wartosc)
    except ValueError:
        raise BladCsv(f"wiersz {numer_wiersza}: kolumna {kolumna} nie jest liczbą ({wartosc!r})") from None
