import threading
import cv2

from kivy.config import Config
Config.set("graphics", "fullscreen", "1")

from kivy.app import App
from kivy.clock import Clock
from kivy.graphics.texture import Texture
from kivy.uix.boxlayout import BoxLayout

from telemetry import telemetry
from controller_runner import start_controller

# ESP32 CameraWebServer MJPEG Stream
CAM_URL = "http://192.168.130.136:81/stream"

class Dashboard(BoxLayout):
    pass

class DashboardApp(App):

    def build(self):

        # Start controller background thread
        start_controller()

        self.dashboard = Dashboard()

        # Camera variables
        self.cap = None
        self.latest_frame = None
        self.camera_running = True

        # Start camera after UI loads
        Clock.schedule_once(
            self.start_camera_stream,
            1.0
        )

        # Telemetry updates
        Clock.schedule_interval(
            self.update_dashboard,
            0.1
        )

        return self.dashboard

    # --------------------------------------------------
    # CAMERA
    # --------------------------------------------------

    def start_camera_stream(self, dt):

        print(f"[INFO] Opening camera stream: {CAM_URL}")

        self.cap = cv2.VideoCapture(
            CAM_URL,
            cv2.CAP_FFMPEG
        )

        if not self.cap.isOpened():
            print("[ERROR] Failed to open camera stream")
            return

        print("[INFO] Camera stream connected")

        threading.Thread(
            target=self.camera_worker,
            daemon=True
        ).start()

        Clock.schedule_interval(
            self.display_frame,
            1.0 / 30.0
        )

    def camera_worker(self):

        while self.camera_running:

            try:

                if self.cap is None:
                    continue

                ret, frame = self.cap.read()

                if not ret:

                    print("[CAM] Stream lost. Reconnecting...")

                    try:
                        self.cap.release()
                    except:
                        pass

                    self.cap = cv2.VideoCapture(
                        CAM_URL,
                        cv2.CAP_FFMPEG
                    )

                    continue

                self.latest_frame = frame

            except Exception as e:

                print(f"[CAM ERROR] {e}")

    def display_frame(self, dt):

        if self.latest_frame is None:
            return

        frame = self.latest_frame

        # Flip for Kivy texture orientation
        frame = cv2.flip(frame, 0)

        texture = Texture.create(
            size=(frame.shape[1], frame.shape[0]),
            colorfmt="bgr"
        )

        texture.blit_buffer(
            frame.tobytes(),
            colorfmt="bgr",
            bufferfmt="ubyte"
        )

        self.dashboard.ids.cam.texture = texture

    # --------------------------------------------------
    # TELEMETRY
    # --------------------------------------------------

    def update_dashboard(self, dt):

        self.dashboard.ids.steering.text = (
            f"{telemetry['steering']}°"
        )

        self.dashboard.ids.throttle.text = (
            f"{telemetry['throttle']}%"
        )

        self.dashboard.ids.brake.text = (
            f"{telemetry['brake']}%"
        )

        self.dashboard.ids.throttle_bar.value = (
            telemetry["throttle"]
        )

        self.dashboard.ids.brake_bar.value = (
            telemetry["brake"]
        )

        self.dashboard.ids.gear.text = (
            telemetry["gear"]
        )

        self.dashboard.ids.speed.text = (
            f"{telemetry['kmh']} km/h"
        )

        rpm_val = telemetry.get("rpm", 0)

        # Update GPS/RPM display
        self.dashboard.ids.gps.text = (
            
            f"GPS: {telemetry['lat']:.6f}, "
            f"{telemetry['lng']:.6f}"
        )

        # Update dedicated RPM label
        if "rpm" in self.dashboard.ids:
            self.dashboard.ids.rpm.text = f"{rpm_val} RPM"

        # Connection Status
        if telemetry["status"] == "ONLINE":

            self.dashboard.ids.status.text = "STATUS: ONLINE"
            self.dashboard.ids.status.color = (
                0, 1, 0, 1
            )

        else:

            self.dashboard.ids.status.text = "STATUS: OFFLINE"
            self.dashboard.ids.status.color = (
                1, 0, 0, 1
            )

    # --------------------------------------------------
    # CLEANUP
    # --------------------------------------------------

    def on_stop(self):

        print("[INFO] Closing application")

        self.camera_running = False

        if self.cap is not None:
            try:
                self.cap.release()
            except:
                pass

if __name__ == "__main__":
    DashboardApp().run()

