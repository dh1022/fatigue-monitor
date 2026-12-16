"""Find which camera number is your USB webcam.

    python find_camera.py

Tries cameras 0-4 and shows each working one for 3 seconds with its number on screen.
Put the number of the one you want in secrets.env as FM_CAMERA=<number>.
"""
import time

import cv2

found = []
for i in range(5):
    cap = cv2.VideoCapture(i)
    if not cap.isOpened():
        cap.release()
        continue
    ok, frame = cap.read()
    if not ok:
        cap.release()
        continue
    h, w = frame.shape[:2]
    found.append(i)
    print(f"Camera {i}: working, {w}x{h}")
    end = time.time() + 3
    while time.time() < end:
        ok, frame = cap.read()
        if ok:
            cv2.putText(frame, f"Camera {i}", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 255, 0), 3)
            cv2.imshow("find_camera", frame)
        cv2.waitKey(1)
    cap.release()
cv2.destroyAllWindows()
if found:
    print(f"\nWorking cameras: {found}. Put the USB one in secrets.env, e.g. FM_CAMERA={found[-1]}")
else:
    print("No camera found. Check the USB cable and that no other app (Teams, Zoom, Camera) is using it.")
