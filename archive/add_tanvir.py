import os
import cv2

os.makedirs("faces", exist_ok=True)
cap = cv2.VideoCapture(0)

print("Look at the camera and press [SPACEBAR] to enroll Tanvir.")

while True:
  ret, frame = cap.read()
  if not ret:
    break

  cv2.putText(
      frame,
      "Press SPACEBAR to save Tanvir",
      (30, 40),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.8,
      (0, 255, 0),
      2,
  )
  cv2.imshow("Enroll Tanvir", frame)

  key = cv2.waitKey(1) & 0xFF
  if key == 32:  # Spacebar
    save_path = os.path.join("faces", "Tanvir.jpg")
    cv2.imwrite(save_path, frame)
    print(f"✅ Successfully saved {save_path}!")
    break
  elif key == ord("q"):
    break

cap.release()
cv2.destroyAllWindows()