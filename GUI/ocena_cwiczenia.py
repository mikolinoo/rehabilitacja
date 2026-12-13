"""Ocena ćwiczenia z kątów całego filmu. Tylko obliczenia, bez wyświetlania.

Kopia z olaf/InzRehb3.py (CWICZENIA, ocen_zgodnosc_cwiczenia), bez drukowania i zapisu raportu.
Do zastąpienia importem, gdy osoba 1 wydzieli to do modułu bez mediapipe.
Wejście: lista wyników klatek z polem "angles_sides" ({"left_elbow": kąt albo None, ...}).
"""

from GUI.gui_data_format import bezpieczny_odczyt

CWICZENIA = {
    "zginanie_lokci": {
        "opis": "Zginanie łokci",
        "wymagane_katy": ["left_elbow", "right_elbow"],
        "max_kat_zgiecia": 65.0,
        "min_kat_wyprostu": 145.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
    "unoszenie_ramion": {
        "opis": "Unoszenie ramion",
        "wymagane_katy": ["left_shoulder", "right_shoulder"],
        "max_kat_zgiecia": 35.0,
        "min_kat_wyprostu": 120.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
    "przysiady": {
        "opis": "Przysiady",
        "wymagane_katy": ["left_knee", "right_knee"],
        "max_kat_zgiecia": 100.0,
        "min_kat_wyprostu": 155.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
}

DOMYSLNE_CWICZENIE = "zginanie_lokci"

STAWY_PL = {"shoulder": "bark", "elbow": "łokieć", "hip": "biodro", "knee": "kolano"}


def lista_cwiczen():
    """(klucz, polski opis) dla każdego ćwiczenia, w kolejności ze słownika."""
    return [(klucz, wzorzec["opis"]) for klucz, wzorzec in CWICZENIA.items()]


def ocen_cwiczenie(wyniki, nazwa_cwiczenia):
    """Ocena ćwiczenia dla całego filmu. Zwraca słownik (zawsze te same klucze).

    Dla każdej strony: zakres ruchu (ROM) = największy − najmniejszy kąt.
    LSI = mniejszy zakres / większy zakres · 100 (100 % = obie strony ruszają się tak samo).
    Zgodne = brak odchyleń. Gdy nie da się ocenić, dostepna = False z powodem.
    """
    wzorzec = CWICZENIA.get(nazwa_cwiczenia)
    if wzorzec is None:
        return _niedostepna(f"nieznane ćwiczenie: {nazwa_cwiczenia}", nazwa_cwiczenia)
    liczba_klatek = len(wyniki)
    if liczba_klatek == 0:
        return _niedostepna("brak wyników – poczekaj na koniec analizy", nazwa_cwiczenia)

    katy = wzorzec["wymagane_katy"]
    if all(not _wartosci(wyniki, kat) for kat in katy):
        return _niedostepna("w danych nie ma kątów – ocena niedostępna", nazwa_cwiczenia)

    strony = []
    bledy = []
    zakresy = {}  # ROM tylko dla stron widocznych
    for kat in katy:
        wartosci = _wartosci(wyniki, kat)
        strona, staw = kat.split("_", 1)
        widocznosc = len(wartosci) / liczba_klatek * 100.0
        wiersz = {
            "staw": staw,
            "strona": "L" if strona == "left" else "P",
            "widocznosc_proc": widocznosc,
            "min": None,
            "max": None,
            "rom": None,
            "zgiecie_ok": None,
            "wyprost_ok": None,
        }
        strony.append(wiersz)

        if widocznosc < wzorzec["min_widocznosc_proc"] or len(wartosci) < 2:
            bledy.append(f"Słabo widać: {_opis_kata(kat)} ({widocznosc:.0f} % klatek)")
            continue

        kat_min = min(wartosci)
        kat_max = max(wartosci)
        rom = kat_max - kat_min
        zgiecie_ok = kat_min <= wzorzec["max_kat_zgiecia"]
        wyprost_ok = kat_max >= wzorzec["min_kat_wyprostu"]
        wiersz.update(min=kat_min, max=kat_max, rom=rom, zgiecie_ok=zgiecie_ok, wyprost_ok=wyprost_ok)
        zakresy[kat] = rom

        if not zgiecie_ok:
            bledy.append(f"{_opis_kata(kat)} nie zgina się dość (najmniejszy kąt {kat_min:.0f}°, trzeba do {wzorzec['max_kat_zgiecia']:.0f}°)")
        if not wyprost_ok:
            bledy.append(f"{_opis_kata(kat)} nie prostuje się dość (największy kąt {kat_max:.0f}°, trzeba {wzorzec['min_kat_wyprostu']:.0f}°)")

    lsi = None
    lewy, prawy = katy
    if lewy in zakresy and prawy in zakresy and max(zakresy[lewy], zakresy[prawy]) > 0:
        rom_l = zakresy[lewy]
        rom_p = zakresy[prawy]
        lsi = min(rom_l, rom_p) / max(rom_l, rom_p) * 100.0
        if lsi < wzorzec["min_lsi_proc"]:
            bledy.append(f"Strony ruszają się różnie: LSI {lsi:.0f} % (trzeba {wzorzec['min_lsi_proc']:.0f} %)")

    return {
        "dostepna": True,
        "powod": None,
        "nazwa": nazwa_cwiczenia,
        "opis": wzorzec["opis"],
        "cele": {klucz: wzorzec[klucz] for klucz in ("max_kat_zgiecia", "min_kat_wyprostu", "min_widocznosc_proc", "min_lsi_proc")},
        "strony": strony,
        "lsi": lsi,
        "zgodne": not bledy,
        "odchylenia": bledy,
    }


def _wartosci(wyniki, kat):
    """Kąty danej strony we wszystkich klatkach, bez brakujących (None)."""
    wartosci = []
    for wynik in wyniki:
        kat_w_klatce = bezpieczny_odczyt(wynik, "angles_sides", kat)
        if kat_w_klatce is not None:
            wartosci.append(kat_w_klatce)
    return wartosci


def _opis_kata(kat):
    """Opis do komunikatów, np. „łokieć L” dla „left_elbow”."""
    strona, staw = kat.split("_", 1)
    return f"{STAWY_PL.get(staw, staw)} {'L' if strona == 'left' else 'P'}"


def _niedostepna(powod, nazwa):
    return {
        "dostepna": False,
        "powod": powod,
        "nazwa": nazwa,
        "opis": CWICZENIA[nazwa]["opis"] if nazwa in CWICZENIA else None,
        "cele": {},
        "strony": [],
        "lsi": None,
        "zgodne": False,
        "odchylenia": [],
    }
