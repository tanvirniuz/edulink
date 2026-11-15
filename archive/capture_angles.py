import os
import cv2

os.makedirs("faces", exist_ok=True)
name = input("Enter name to register (e.g. Tanvir): ").strip()
cap = cv2.VideoCapture(0)

count = 1
print("\nLook at the camera.")
print("👉 Take photo 1: Looking straight ahead")
print("👉 Take photo 2: Slight turn to the left")
print("👉 Take photo 3: Slight turn to the right")
print("Press [SPACEBAR] to capture each photo.\n")

while count <= 3:
  ret, frame = cap.read()
  if not ret:
    break

  cv2.putText(
      frame,
      f"Capture {name} #{count}/3 - Press SPACEBAR",
      (30, 40),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.7,
      (0, 255, 0),
      2,
  )
  cv2.imshow("Enrollment Helper", frame)

  key = cv2.waitKey(1) & 0xFF
  if key == 32:  # Spacebar pressed
    filename = os.path.join("faces", f"{name}_{count}.jpg")
    cv2.imwrite(filename, frame)
    print(f"✅ Saved: {filename}")
    count += 1
  elif key == ord("q"):
    break

cap.release()
cv2.destroyAllWindows()
print("\n🎉 Completed 3-angle capture!")