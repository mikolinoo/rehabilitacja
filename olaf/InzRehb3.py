import os

os.environ["GLOG_minloglevel"] = "2"
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "2"

import csv
import math
import time
import urllib.request
from pathlib import Path
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

FOLDER_SKRYPTU = Path(__file__).parent
MODEL_PATH = FOLDER_SKRYPTU / "pose_landmarker_lite.task"
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task"
)

PROG_WIDOCZNOSCI = 0.65
ALPHA_EMA = 0.3

STAWY = {
    "left_shoulder": 11,
    "right_shoulder": 12,
    "left_elbow": 13,
    "right_elbow": 14,
    "left_wrist": 15,
    "right_wrist": 16,
    "left_hip": 23,
    "right_hip": 24,
    "left_knee": 25,
    "right_knee": 26,
    "left_ankle": 27,
    "right_ankle": 28,
}

KATY = {
    "left_elbow": ("left_shoulder", "left_elbow", "left_wrist"),
    "right_elbow": ("right_shoulder", "right_elbow", "right_wrist"),
    "left_shoulder": ("left_hip", "left_shoulder", "left_elbow"),
    "right_shoulder": ("right_hip", "right_shoulder", "right_elbow"),
    "left_knee": ("left_hip", "left_knee", "left_ankle"),
    "right_knee": ("right_hip", "right_knee", "right_ankle"),
    "left_hip": ("left_shoulder", "left_hip", "left_knee"),
    "right_hip": ("right_shoulder", "right_hip", "right_knee"),
}

CWICZENIA = {
    "zginanie_lokci": {
        "opis": "Zginanie przedramion w stawach łokciowych",
        "wymagane_katy": ["left_elbow", "right_elbow"],
        "max_kat_zgiecia": 65.0,
        "min_kat_wyprostu": 145.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
    "unoszenie_ramion": {
        "opis": "Odwodzenie / unoszenie ramion w stawach barkowych",
        "wymagane_katy": ["left_shoulder", "right_shoulder"],
        "max_kat_zgiecia": 35.0,
        "min_kat_wyprostu": 120.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
    "przysiady": {
        "opis": "Przysiad obunóż (analiza stawów kolanowych)",
        "wymagane_katy": ["left_knee", "right_knee"],
        "max_kat_zgiecia": 100.0,
        "min_kat_wyprostu": 155.0,
        "min_widocznosc_proc": 70.0,
        "min_lsi_proc": 85.0,
    },
}


def pobierz_model():
    if not MODEL_PATH.exists():
        print("Pobieranie lekkiego modelu MediaPipe Pose...")
        urllib.request.urlretrieve(MODEL_URL, str(MODEL_PATH))


def policz_kat(a, b, c):
    kat = abs(math.degrees(math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(a[1] - b[1], a[0] - b[0])))
    return 360.0 - kat if kat > 180.0 else kat


def filtr_ema(nowa_wartosc: float, poprzednia_wartosc: float | None, alpha: float = ALPHA_EMA) -> float:
    if poprzednia_wartosc is None:
        return nowa_wartosc
    return alpha * nowa_wartosc + (1.0 - alpha) * poprzednia_wartosc


def testy_jednostkowe_katow():
    kat_90 = policz_kat((0.0, 100.0), (0.0, 0.0), (100.0, 0.0))
    assert math.isclose(kat_90, 90.0, abs_tol=1e-6), f"Oczekiwano 90.0, otrzymano {kat_90}"

    kat_180 = policz_kat((0.0, 0.0), (50.0, 0.0), (100.0, 0.0))
    assert math.isclose(kat_180, 180.0, abs_tol=1e-6), f"Oczekiwano 180.0, otrzymano {kat_180}"

    kat_0 = policz_kat((100.0, 0.0), (0.0, 0.0), (50.0, 0.0))
    assert math.isclose(kat_0, 0.0, abs_tol=1e-6), f"Oczekiwano 0.0, otrzymano {kat_0}"

    kat_135 = policz_kat((100.0, 0.0), (0.0, 0.0), (-100.0, 100.0))
    assert math.isclose(kat_135, 135.0, abs_tol=1e-6), f"Oczekiwano 135.0, otrzymano {kat_135}"

    kat_lewy = policz_kat((100.0, 200.0), (100.0, 300.0), (200.0, 300.0))
    kat_prawy = policz_kat((500.0, 200.0), (500.0, 300.0), (400.0, 300.0))
    assert math.isclose(kat_lewy, kat_prawy, abs_tol=1e-6), f"Brak symetrii: {kat_lewy} != {kat_prawy}"

    assert math.isclose(filtr_ema(100.0, None, alpha=0.5), 100.0, abs_tol=1e-6)
    assert math.isclose(filtr_ema(120.0, 100.0, alpha=0.5), 110.0, abs_tol=1e-6)

    print("[OK] Testy jednostkowe kątów i filtru zaliczone (6/6).")


def wybierz_cwiczenie() -> str:
    dostepne = list(CWICZENIA.keys())
    print("\nWybierz ćwiczenie do oceny:")
    for nr, nazwa in enumerate(dostepne, start=1):
        print(f"  {nr}. {nazwa} - {CWICZENIA[nazwa]['opis']}")

    wybor = input("Wpisz numer (1-3) lub nazwę ćwiczenia [Enter = 1]: ").strip()
    if wybor.isdigit() and 1 <= int(wybor) <= len(dostepne):
        return dostepne[int(wybor) - 1]
    if wybor in CWICZENIA:
        return wybor
    return dostepne[0]


def ocen_zgodnosc_cwiczenia(
    historia_katow: dict[str, list[float]],
    nazwa_cwiczenia: str,
    liczba_klatek: int,
):
    if nazwa_cwiczenia not in CWICZENIA:
        print(f"[BŁĄD] Nieznane ćwiczenie: '{nazwa_cwiczenia}'. Dostępne: {list(CWICZENIA.keys())}")
        return

    if liczba_klatek == 0:
        print("[BŁĄD] Brak zarejestrowanych klatek do oceny.")
        return

    wzorzec = CWICZENIA[nazwa_cwiczenia]
    linie = [
        "",
        "=" * 55,
        f"OCENA ZGODNOŚCI Z ĆWICZENIEM: {nazwa_cwiczenia.upper()}",
        f"Opis: {wzorzec['opis']}",
        "=" * 55,
    ]

    bledy = []
    zakresy_rom = {}

    for staw in wzorzec["wymagane_katy"]:
        wartosci = historia_katow.get(staw, [])
        widocznosc_proc = (len(wartosci) / liczba_klatek) * 100.0

        linie.append(f"\nStaw [{staw}]:")
        linie.append(f"  - Widoczność w nagraniu: {widocznosc_proc:.1f}% (wymagane >= {wzorzec['min_widocznosc_proc']}%)")

        if widocznosc_proc < wzorzec["min_widocznosc_proc"] or len(wartosci) < 2:
            bledy.append(f"Zbyt mała widoczność stawu {staw} ({widocznosc_proc:.1f}%) - zły kadr lub zasłonięcie")
            continue

        kat_min = min(wartosci)
        kat_max = max(wartosci)
        rom = kat_max - kat_min
        zakresy_rom[staw] = rom

        linie.append(f"  - Osiągnięte zgięcie (min):  {kat_min:.1f}° (cel <= {wzorzec['max_kat_zgiecia']}°)")
        linie.append(f"  - Osiągnięty wyprost (max):  {kat_max:.1f}° (cel >= {wzorzec['min_kat_wyprostu']}°)")
        linie.append(f"  - Zakres ruchu (ROM):        {rom:.1f}°")

        if kat_min > wzorzec["max_kat_zgiecia"]:
            bledy.append(f"{staw}: niepełne zgięcie ({kat_min:.1f}° > {wzorzec['max_kat_zgiecia']}°)")
        if kat_max < wzorzec["min_kat_wyprostu"]:
            bledy.append(f"{staw}: niepełny wyprost ({kat_max:.1f}° < {wzorzec['min_kat_wyprostu']}°)")

    lewy_staw, prawy_staw = wzorzec["wymagane_katy"]
    if lewy_staw in zakresy_rom and prawy_staw in zakresy_rom:
        rom_l = zakresy_rom[lewy_staw]
        rom_p = zakresy_rom[prawy_staw]
        if max(rom_l, rom_p) > 0:
            lsi = (min(rom_l, rom_p) / max(rom_l, rom_p)) * 100.0
            linie.append(
                f"\nSymetria ruchu (LSI): {lsi:.1f}% (L={rom_l:.1f}° vs P={rom_p:.1f}°, próg >= {wzorzec['min_lsi_proc']}%)"
            )
            if lsi < wzorzec["min_lsi_proc"]:
                bledy.append(f"Wykryto asymetrię ruchu: LSI = {lsi:.1f}% < {wzorzec['min_lsi_proc']}%")

    linie.append("\n" + "-" * 55)
    if not bledy:
        linie.append("WERDYKT: [ZGODNE] Dane są poprawne i zgodne z zadanym ćwiczeniem.")
    else:
        linie.append("WERDYKT: [NIEZGODNE] Wykryto następujące odchylenia:")
        for b in bledy:
            linie.append(f"  * {b}")
    linie.append("=" * 55 + "\n")

    raport_tekst = "\n".join(linie)
    print(raport_tekst, flush=True)


    sciezka_raportu = FOLDER_SKRYPTU / "raport_zgodnosci.txt"
    sciezka_raportu.write_text(raport_tekst, encoding="utf-8")
    print(f"Raport zapisano też do pliku: {sciezka_raportu}", flush=True)


class AnalizatorPozy:
    """Analiza pojedynczych klatek: punkty, kąty raw i smooth (EMA). Landmarker i stan EMA żyją między klatkami."""

    def __init__(self):
        pobierz_model()
        opcje = vision.PoseLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=str(MODEL_PATH)),
            running_mode=vision.RunningMode.VIDEO,  # tryb VIDEO: czas_ms musi rosnąć
            num_poses=1,
            min_pose_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self._landmarker = vision.PoseLandmarker.create_from_options(opcje)
        self._poprzednie_katy = {k: None for k in KATY}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.zamknij()

    def przetworz_klatke(self, klatka, czas_ms, rysuj=False):
        """Wynik jednej klatki BGR. rysuj=True dorysowuje punkty na klatce (okno kamery)."""
        klatka_rgb = cv2.cvtColor(klatka, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=klatka_rgb)
        wynik = self._landmarker.detect_for_video(mp_image, czas_ms)

        h, w, _ = klatka.shape
        widoczne_punkty = {}
        landmarks = {}
        if wynik.pose_landmarks:
            punkty = wynik.pose_landmarks[0]
            for nazwa, idx in STAWY.items():
                p = punkty[idx]
                vis = p.visibility or 0.0
                w_kadrze = (0.0 <= p.x <= 1.0) and (0.0 <= p.y <= 1.0)
                if vis >= PROG_WIDOCZNOSCI and w_kadrze:
                    landmarks[nazwa] = (p.x, p.y, vis)
                    widoczne_punkty[nazwa] = (p.x * w, p.y * h)
                    if rysuj:
                        cv2.circle(klatka, (int(p.x * w), int(p.y * h)), 5, (0, 255, 0), -1)
                elif rysuj and w_kadrze:
                    cv2.circle(klatka, (int(p.x * w), int(p.y * h)), 5, (0, 0, 255), -1)

        katy_raw = {}
        katy_smooth = {}
        for nazwa_kata, (a, b, c) in KATY.items():
            if a in widoczne_punkty and b in widoczne_punkty and c in widoczne_punkty:
                kat_raw = policz_kat(widoczne_punkty[a], widoczne_punkty[b], widoczne_punkty[c])
                kat_smooth = filtr_ema(kat_raw, self._poprzednie_katy[nazwa_kata], ALPHA_EMA)
                self._poprzednie_katy[nazwa_kata] = kat_smooth
                katy_raw[nazwa_kata] = kat_raw
                katy_smooth[nazwa_kata] = kat_smooth
            else:
                self._poprzednie_katy[nazwa_kata] = None
                katy_raw[nazwa_kata] = None
                katy_smooth[nazwa_kata] = None

        return {"landmarks": landmarks or None, "angles": katy_smooth, "angles_raw": katy_raw}

    def zamknij(self):
        self._landmarker.close()


def wideo_do_csv(zrodlo: str | int, nazwa_csv: str = "dane_klatki.csv", zadane_cwiczenie: str = "zginanie_lokci"):
    if isinstance(zrodlo, str):
        sciezka_wideo = Path(zrodlo)
        if not sciezka_wideo.is_absolute():
            sciezka_wideo = FOLDER_SKRYPTU / sciezka_wideo
        if not sciezka_wideo.exists():
            raise FileNotFoundError(f"Nie znaleziono pliku: {sciezka_wideo}")
        cap = cv2.VideoCapture(str(sciezka_wideo))
        tryb_kamerki = False
    else:
        cap = cv2.VideoCapture(zrodlo, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(zrodlo)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        tryb_kamerki = True

    if not cap.isOpened():
        raise RuntimeError(f"Nie można uruchomić źródła wideo: {zrodlo}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    sciezka_csv = FOLDER_SKRYPTU / nazwa_csv

    naglowki = ["frame", "time_s"]
    for nazwa in STAWY:
        naglowki.extend([f"{nazwa}_x", f"{nazwa}_y"])
    for nazwa_kata in KATY:
        naglowki.extend([f"{nazwa_kata}_kat_raw", f"{nazwa_kata}_kat_smooth"])

    nazwa_okna = "Analiza ruchu - wcisnij Q lub zamknij okno"
    if tryb_kamerki:
        cv2.namedWindow(nazwa_okna, cv2.WINDOW_NORMAL)
        cv2.setWindowProperty(nazwa_okna, cv2.WND_PROP_TOPMOST, 1)

    print(f"Start przetwarzania klatek | Zadane ćwiczenie: {zadane_cwiczenie}")

    with (
        open(sciezka_csv, mode="w", newline="", encoding="utf-8") as plik_csv,
        AnalizatorPozy() as analizator,
    ):
        writer = csv.writer(plik_csv)
        writer.writerow(naglowki)

        nr_klatki = 0
        start_time = time.perf_counter()
        ostatni_czas_ms = -1
        historia_katow = {k: [] for k in KATY}

        while cap.isOpened():
            ret, klatka = cap.read()
            if not ret:
                break

            if tryb_kamerki:
                czas_ms = int((time.perf_counter() - start_time) * 1000)
                if czas_ms <= ostatni_czas_ms:
                    czas_ms = ostatni_czas_ms + 1
                ostatni_czas_ms = czas_ms
                czas_s = round(czas_ms / 1000.0, 3)
            else:
                czas_ms = int((nr_klatki / fps) * 1000)
                czas_s = round(nr_klatki / fps, 3)

            wynik = analizator.przetworz_klatke(klatka, czas_ms, rysuj=tryb_kamerki)

            wiersz = [nr_klatki, czas_s]
            for nazwa in STAWY:
                punkt = (wynik["landmarks"] or {}).get(nazwa)
                if punkt is None:
                    wiersz.extend(["", ""])  # punktu nie ma w tej klatce
                else:
                    wiersz.extend([round(punkt[0], 4), round(punkt[1], 4)])

            for nazwa_kata in KATY:
                kat_raw = wynik["angles_raw"][nazwa_kata]
                kat_smooth = wynik["angles"][nazwa_kata]
                if kat_smooth is None:
                    wiersz.extend(["", ""])
                else:
                    historia_katow[nazwa_kata].append(kat_smooth)
                    wiersz.extend([round(kat_raw, 1), round(kat_smooth, 1)])

            writer.writerow(wiersz)
            nr_klatki += 1

            if nr_klatki % 30 == 0:
                plik_csv.flush()
                print(f"Przetworzono klatek: {nr_klatki}")

            if tryb_kamerki:
                cv2.putText(
                    klatka,
                    f"Klatka: {nr_klatki} | {zadane_cwiczenie} | Q = zakoncz",
                    (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 255, 0),
                    2,
                )
                cv2.imshow(nazwa_okna, klatka)

            
                klawisz = cv2.waitKey(1) & 0xFF
                zamknieto_okno = cv2.getWindowProperty(nazwa_okna, cv2.WND_PROP_VISIBLE) < 1
                if klawisz in (ord("q"), ord("Q"), 27) or zamknieto_okno:
                    break

    cap.release()
    cv2.destroyAllWindows()
    print(f"Zakończono! Zapisano {nr_klatki} klatek do: {sciezka_csv}")

    ocen_zgodnosc_cwiczenia(historia_katow, zadane_cwiczenie, nr_klatki)


if __name__ == "__main__":
    testy_jednostkowe_katow()
    wybrane_cwiczenie = wybierz_cwiczenie()  
    wideo_do_csv(0, "dane_klatki.csv", zadane_cwiczenie=wybrane_cwiczenie)