"""Format danych przekazywanych z workera do GUI. Opis: docs/format_danych_gui.md."""

# Stawy, dla których liczymy kąty i SI.
DEFAULT_JOINTS = ["shoulder", "elbow", "hip", "knee"]

def bezpieczny_odczyt(dane, *klucze):
    """Wchodzi w zagnieżdżony słownik i zwraca wartość albo None, gdy klucza brak."""
    biezacy = dane
    for klucz in klucze:
        if not isinstance(biezacy, dict) or klucz not in biezacy:
            return None  # brakuje klucza, więc nie ma czego czytać
        biezacy = biezacy[klucz]
    return biezacy  # może być None, jeśli tak było w danych


def formatuj_czas(sekundy):
    """Zamienia sekundy na tekst mm:ss.s, np. 65.25 -> '01:05.2'."""
    dziesiate = round(sekundy * 10)  # liczymy w dziesiątych sekundy, żeby nie wyszło „60.0”
    minuty, reszta = divmod(dziesiate, 600)
    return f"{minuty:02d}:{reszta / 10:04.1f}"
