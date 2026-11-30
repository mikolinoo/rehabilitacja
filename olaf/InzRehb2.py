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

# PARAMETRYYY ----------------------------------------------------------------#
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
#katy nowe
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


def pobierz_model():
    if not MODEL_PATH.exists():
        print("Pobieranie lekkiego modelu MediaPipe Pose...")
        urllib.request.urlretrieve(MODEL_URL, str(MODEL_PATH))

#Dodana funkcj wyliczania katow
def policz_kat(a, b, c):
    kat = abs(math.degrees(math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(a[1] - b[1], a[0] - b[0])))
    return 360.0 - kat if kat > 180.0 else kat


def wideo_do_csv(zrodlo: str | int, nazwa_csv: str = "dane_klatki.csv"):
    pobierz_model()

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

    opcje = vision.PoseLandmarkerOptions(
        base_options=python.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=vision.RunningMode.VIDEO,
        num_poses=1,
        min_pose_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    )

    nazwa_okna = "Analiza ruchu - wcisnij Q aby zapisac i wyjsc"
    if tryb_kamerki:
        cv2.namedWindow(nazwa_okna, cv2.WINDOW_NORMAL)
        cv2.setWindowProperty(nazwa_okna, cv2.WND_PROP_TOPMOST, 1)

    print("Start przetwarzania klatek...")

    with (
        open(sciezka_csv, mode="w", newline="", encoding="utf-8") as plik_csv,
        vision.PoseLandmarker.create_from_options(opcje) as landmarker,
    ):
        writer = csv.writer(plik_csv)
        writer.writerow(naglowki)

        nr_klatki = 0
        start_time = time.perf_counter()
        ostatni_czas_ms = -1
        poprzednie_katy = {k: None for k in KATY}  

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

            klatka_rgb = cv2.cvtColor(klatka, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=klatka_rgb)
            wynik = landmarker.detect_for_video(mp_image, czas_ms)

            wiersz = [nr_klatki, czas_s]
            h, w, _ = klatka.shape
            widoczne_punkty = {}  

            if wynik.pose_landmarks:
                punkty = wynik.pose_landmarks[0]
                for nazwa, idx in STAWY.items():
                    p = punkty[idx]
                    vis = p.visibility or 0.0

                    # parametr vis vs widocznosc
                    if vis >= PROG_WIDOCZNOSCI and (0.0 <= p.x <= 1.0) and (0.0 <= p.y <= 1.0):
                        wiersz.extend([round(p.x, 4), round(p.y, 4)])
                        widoczne_punkty[nazwa] = (p.x * w, p.y * h)
                        if tryb_kamerki:
                            cv2.circle(klatka, (int(p.x * w), int(p.y * h)), 5, (0, 255, 0), -1)
                    else:
                        wiersz.extend(["0", "0"])
                        if tryb_kamerki and (0.0 <= p.x <= 1.0) and (0.0 <= p.y <= 1.0):
                            cv2.circle(klatka, (int(p.x * w), int(p.y * h)), 5, (0, 0, 255), -1)
            else:
                wiersz.extend([""] * (len(STAWY) * 2))
            #katy raw oraz smooth 
            for nazwa_kata, (a, b, c) in KATY.items():
                if a in widoczne_punkty and b in widoczne_punkty and c in widoczne_punkty:
                    kat_raw = policz_kat(widoczne_punkty[a], widoczne_punkty[b], widoczne_punkty[c])
                    if poprzednie_katy[nazwa_kata] is None:
                        kat_smooth = kat_raw
                    else:
                        kat_smooth = ALPHA_EMA * kat_raw + (1.0 - ALPHA_EMA) * poprzednie_katy[nazwa_kata]
                    poprzednie_katy[nazwa_kata] = kat_smooth
                    wiersz.extend([round(kat_raw, 1), round(kat_smooth, 1)])
                else:
                    poprzednie_katy[nazwa_kata] = None
                    wiersz.extend(["0", "0"])

            writer.writerow(wiersz)
            nr_klatki += 1

            if nr_klatki % 30 == 0:
                plik_csv.flush()
                print(f"Przetworzono klatek: {nr_klatki}")
    
            
            if tryb_kamerki:
                cv2.putText(
                    klatka,
                    f"Klatka: {nr_klatki} | Q = zakoncz",
                    (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 0),
                    2,
                )
                cv2.imshow(nazwa_okna, klatka)

                if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q")):
                    break

    cap.release()
    cv2.destroyAllWindows()
    print(f"Zakończono! Zapisano {nr_klatki} klatek do: {sciezka_csv}")


if __name__ == "__main__":
    wideo_do_csv(0, "dane_klatki.csv")