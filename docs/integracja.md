# Podłączenie kodu analizy

## Jak to działa teraz

1. Użytkownik otwiera film. Program czyta go klatka po klatce.
2. Każdą klatkę przekazuje do 'potoku' (fragmentu kodu, który liczy wynik). Potok to analiza MediaPipe (`PotokAnaliza`) albo odczyt z pliku CSV (`PotokCsv`). Każda klatka idzie do potoku dokładnie raz, po kolei od klatki 0, a pełny wynik jest zapamiętywany w workerze.
3. Gdy cały film jest policzony, program liczy średnią symetrii i zdarzenia na zapamiętanych wynikach. To robi się szybko, więc zmiana progu działa od razu, bez ponownego liczenia klatek.
4. Odtwarzanie i przewijanie biorą obraz z pliku, a wynik z pamięci. Potok nie liczy klatki drugi raz.
5. Okno tylko wyświetla gotowe wyniki.

Potok wybiera funkcja `wybierz_potok` w pliku `GUI/potok.py`. Obecnie: jeśli obok filmu leży CSV o tej samej nazwie, bierze CSV, a jeśli nie, analizę MediaPipe.

## Co brakuje

Funkcję, która dla **jednej klatki** obrazu zwraca:
- położenie punktów ciała (12 punktów, jak w `olaf/InzRehb.py`),
- kąty w stawach lewej i prawej strony,
- symetrię (SI) dla każdego stawu.

Funkcja nie musi zapisywać CSV ani pokazywać okna z kamerą. Ma zwrócić wynik jako słownik w formacie opisanym w `docs/format_danych_gui.md`.

## Co uzupełnić

1. Wkleić kod analizy do nowego pliku `GUI/potok_analiza.py`.
2. W `GUI/potok.py` dopisać klasę `PotokAnaliza`. Dziedziczy po `PotokBazowy`, więc musi mieć trzy metody:
   - `opis_zrodla` – krótka informacja dla paska stanu (typ, nazwa),
   - `analizuj_klatke` – weź klatkę, wywołaj funkcję z kodu analizy i zwróć wynik w formacie GUI,
   - `przelicz_lekkie` – zwróć średnią SI, zdarzenia i ocenę ćwiczenia z wyników całego filmu (liczy je część lekka potoku).
3. Wczytać model rozpoznawania (MediaPipe) **raz**, w konstruktorze klasy, nie przy każdej klatce. Inaczej program będzie bardzo wolny.
4. W funkcji `wybierz_potok` dodac warunek, kiedy używać `PotokAnaliza`.

### Zasady dla potoku (zadanie 10b)

- `analizuj_klatke` dostaje kolejne klatki w kolejności, od klatki 0, **raz na klatkę**. Wołane podczas analizy całego filmu oraz w podglądzie na żywo (`_krok_zywy`). Potok może mieć stan (np. filtr EMA, licznik czasu MediaPipe).
- `rozpocznij()` – wołane przed każdą nową analizą filmu. Zeruje stan potoku: filtr EMA, poprzednie klatki, licznik czasu MediaPipe.
- `zakoncz()` – wołane, gdy potok przestaje być potrzebny: nowy plik, ręcznie wybrany CSV, zamknięcie okna. Zwalnia model.
- Gdzie model MediaPipe:
  - **Tworzyć** w konstruktorze `PotokAnaliza`. Potok powstaje raz przy otwarciu filmu (albo CSV), a nie przy każdej klatce.
  - **Nie zamykać** przy Anuluj. Przy kolejnej analizie `rozpocznij()` zeruje stan, a model zostaje.
  - **Zamykać** w `zakoncz()`.
- Dlaczego `rozpocznij()` jest potrzebne: MediaPipe w trybie VIDEO wymaga rosnących znaczników czasu. Druga analiza od klatki 0 bez zerowania stanu rzuciłaby błąd albo dałaby inne wyniki w filtrze EMA.
- `przelicz_lekkie(wyniki, ustawienia)` dostaje pełne zapamiętane wyniki całego filmu, z kątami i punktami. Ustawia `si["total"]` w tych wynikach i zwraca `(wykres, zdarzenia, ocena)`. Dzięki temu ocena całego ćwiczenia (ROM, LSI) ma dostęp do kątów wszystkich klatek.
- Brak wyniku dla klatki (np. po Anuluj): okno pokazuje obraz z pliku bez szkieletu i wykresu, a w pasku stanu jest komunikat „Brak wyników”.
5. Uruchomić program na krótkim filmie i sprawdzić, czy punkty pojawiają się na obrazie, a wykres i zdarzenia mają sens.

Odczyt CSV zostaje jako ścieżka do testów z gotowymi filmami. Gdyby był niepotrzebny, usunąć trzeba `PotokCsv`, `GUI/adapter_csv.py` i gałąź CSV w `wybierz_potok`.

## Stan po 10c (MediaPipe w aplikacji)

- `olaf/InzRehb3.py`: pętla klatek przeniesiona do klasy `AnalizatorPozy` (`__init__` tworzy landmarker i stan EMA, `przetworz_klatke(klatka, czas_ms, rysuj)` zwraca punkty i kąty raw/smooth, `zamknij()`). `wideo_do_csv` używa jej i daje CSV identyczny bajt po bajcie jak przed zmianą (sprawdzone na `machanie_kadr`). Okno kamery bez zmian (rysowanie przez parametr `rysuj`).
- `GUI/potok.py`: `PotokAnaliza`. `rozpocznij()` tworzy `AnalizatorPozy`, `zakoncz()` go zamyka, `analizuj_klatke` tłumaczy wynik na format GUI (czas w ms = `int(czas_s * 1000)`, jak w CSV).
- Tłumaczenie kątów i wyniku na format GUI jest w `GUI/potok.py` (`wynik_gui`, `katy_w_formacie_gui`), wspólne dla CSV i MediaPipe. Adapter CSV zwraca tylko surowe dane.
- Wybór potoku: CSV obok filmu → `PotokCsv`, inaczej `PotokAnaliza`. Brak importu `olaf.InzRehb3` → błąd „brak MediaPipe” przy starcie analizy.
- Zmiana w adapterze CSV (poza formatem): prawa kolumna kąta jest czytana także wtedy, gdy lewa jest pusta. Zepsuta wartość po prawej zgłosi teraz błąd zamiast być cicho pominięta.

Dlaczego jeden analizator na analizę: model MediaPipe ładuje się przy `rozpocznij()`, a nie przy każdej klatce. Tryb VIDEO wymaga rosnących znaczników czasu, więc nowa analiza od klatki 0 dostaje nowy landmarker. Anuluj nie zamyka analizatora; zrobi to kolejny `rozpocznij()` lub `zakoncz()`.

## CSV (kąty z CSV)

Adapter (`GUI/adapter_csv.py`) wymaga kolumn `*_kat_smooth`:
- Punkty + 8 kątów `{strona}_{staw}_kat_smooth`: kąty trafiają do tabeli, a SI liczy potok. Plik bez kątów nie jest wczytywany (analiza idzie MediaPipe z ostrzeżeniem).

Konwencja zapisu (puste komórki zamiast `0`):
- punkt z `x = 0` i `y = 0` to brak punktu (nie rysujemy go; `(0, 0)` to lewy górny róg),
- kąt `0` to brak kąta, a staw bez jednej strony jest w całości brakiem,
- brak osoby = puste komórki punktów.

SI tymczasowe: funkcja `si_tymczasowe` w `GUI/potok.py` (wzór |L−R| / (0,5·(L+R)) · 100). Wykres, zdarzenia i kolory kółek korzystają z niej. Do zastąpienia kodem analizy symetrii osoby 2 w `PotokAnaliza` (zadanie 10d).

## Ocena ćwiczenia (zadanie 10e)

Skąd: wzorce ćwiczeń (`CWICZENIA`: cele zgięcia, wyprostu, widoczności, LSI) i logika oceny są w `olaf/InzRehb3.py` (funkcja `ocen_zgodnosc_cwiczenia`). Ta funkcja drukuje raport i zapisuje `raport_zgodnosci.txt`, więc GUI nie może jej wywołać bez zmian. Dlatego `GUI/ocena_cwiczenia.py` ma **kopię** wzorców i logiki, która zwraca słownik (bez drukowania i zapisu). Nie importujemy `olaf/InzRehb3.py` do GUI, bo importuje mediapipe, a ocena ma działać bez niego.

Gdzie liczy się ocena: w części lekkiej potoku (`przelicz_czesc_lekka` w `GUI/potok.py`), po analizie całego filmu. Zmiana ćwiczenia (klucz `exercise` w ustawieniach) przelicza tylko ocenę, bez ponownego czytania filmu. Wynik trafia do sygnału `ocena_cwiczenia` workera i do zakładki „Ocena ćwiczenia”.

Co ocena potrzebuje od potoku: kąty **każdej strony osobno** w każdej klatce, pole `angles_sides` (patrz `docs/format_danych_gui.md`). Kąt zapisany jako 0 albo pusty to brak. Ocena liczy widoczność po stronie, tak jak osoba 1, więc zgubienie jednej strony w klatce nie kasuje drugiej.

Prośba do osoby 1: wydzielić `CWICZENIA` i logikę oceny do modułu bez mediapipe (np. `olaf/ocena.py`), tak żeby zwracały słownik zamiast drukować i zapisywać raport. Wtedy `GUI/ocena_cwiczenia.py` zamieniamy na import tego modułu i zostaje tylko przekształcenie `angles_sides`. Przy zmianie wzorców zmieniamy je w jednym miejscu.

Uwaga: w repozytorium nie ma `olaf/InzRehb.py`; aktualna wersja kodu osoby 1 to `olaf/InzRehb3.py`.

## Do ustalenia

- Kto czyta film: program (OpenCV) czy kod analizy? Wystarczy, że dostanie klatki jako obraz.
- Pamięć pełnych wyników: ok. 3,6 KB na klatkę (zmierzone na danych testowych). Film 30 s to ok. 3 MB, godzina przy 30 klatkach/s to ok. 390 MB. Przy dłuższych filmach trzeba to zmniejszyć (np. punkty jako tablica numpy).
- Jak zapisać sesję: film, dane i ustawienia pod jedną nazwą?
