import os
import cv2

FACES_DIR = "faces"
os.makedirs(FACES_DIR, exist_ok=True)

# 1. Ask for the student's name in terminal
student_name = input("Enter Student Name: ").strip()

if not student_name:
  print("Error: Name cannot be empty.")
  exit()

# Sanitize name for file system (replace spaces with underscores)
clean_name = student_name.replace(" ", "_")
save_path = os.path.join(FACES_DIR, f"{clean_name}.jpg")

# 2. Open Camera
cap = cv2.VideoCapture(0)
print(f"\n📸 Look into the camera.")
print("👉 Press [SPACEBAR] to take snapshot and save.")
print("👉 Press [Q] to cancel.\n")

while True:
  ret, frame = cap.read()
  if not ret:
    print("Failed to access camera.")
    break

  # Show live preview with instructions
  preview = frame.copy()
  cv2.putText(
      preview,
      f"Registering: {clean_name}",
      (20, 40),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.8,
      (0, 255, 0),
      2,
  )
  cv2.putText(
      preview,
      "Press SPACEBAR to capture",
      (20, 80),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.6,
      (255, 255, 255),
      1,
  )

  cv2.imshow("Student Enrollment", preview)
  key = cv2.waitKey(1) & 0xFF

  # Spacebar pressed -> Save snapshot
  if key == 32:
    cv2.imwrite(save_path, frame)
    print(f"✅ Saved photo for '{clean_name}' at: {save_path}")
    break
  elif key == ord("q"):
    print("Enrollment cancelled.")
    break

cap.release()
cv2.destroyAllWindows()