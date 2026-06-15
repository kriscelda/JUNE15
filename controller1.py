#!/usr/bin/env python3
import evdev
from evdev import ecodes
import asyncio
import sys
import json
import websockets

from telemetry import telemetry

# --- CONFIGURATION ---
ESP32_IP = "192.168.130.101"  # Must match your ESP32 IP
MAX_DEGREES = 450.0
WHEEL_DEVICE_NAME = "Logitech G923 Racing Wheel for PlayStation 4 and PC"
GEAR_DEVICE_NAME  = "G923"
websocket = None

connection_status = {
    "connected": False, 
    "success_count": 0, 
    "fail_count": 0
}

state = {
    "steering_deg": 0.0,
    "gear": "NEUTRAL",
    "throttle": 0,
    "brake": 0,
    "clutch": 0,
    "rpm": 0,
    "gps": {"lat": 0.0, "lng": 0.0, "kmh": 0.0}
}

def normalize_to_degrees(v, mi, ma):
    return round(((v - mi) / (ma - mi) * 2 - 1) * MAX_DEGREES, 1)

def normalize_percent(v, mi, ma):
    return int((v - mi) / (ma - mi) * 100)

# ---------------- CONNECTION MANAGER ----------------
async def connection_manager():
    global websocket
    uri = f"ws://{ESP32_IP}:81"
    
    while True:
        try:
            # Relaxed timeouts so Kivy's camera init won't cause an immediate drop
            async with websockets.connect(
                uri,
                ping_interval=5,
                ping_timeout=5,
                close_timeout=2
            ) as ws:
                websocket = ws
                connection_status["connected"] = True
                telemetry["status"] = "ONLINE"
                print(f"\n[WS] Connected to {ESP32_IP}")

                await ws.wait_closed()

        except Exception as e:
            websocket = None
            connection_status["connected"] = False
            telemetry["status"] = "OFFLINE"
            await asyncio.sleep(2)

# ---------------- RECEIVE ----------------
async def websocket_receive_task():
    global websocket
    while True:
        if websocket and connection_status["connected"]:
            try:
                message = await asyncio.wait_for(websocket.recv(), timeout=1.0)
                data = json.loads(message)
                
                if "lat" in data:
                    state["gps"].update(data)
                    telemetry["lat"] = state["gps"].get("lat", 0.0)
                    telemetry["lng"] = state["gps"].get("lng", 0.0)
                    state["gps"].update(data)
            except Exception:
                pass
        await asyncio.sleep(0.02)

# ---------------- TRANSMIT (WITH CUSTOM GAS & SPEED MAPPING) ----------------
async def websocket_transmit_task():
    global websocket
    while True:
        if websocket and connection_status["connected"]:
            try:
                # 1. Steering normalization (0-180)
                steer_val = int((state["steering_deg"] + MAX_DEGREES) * (180 / (MAX_DEGREES * 2)))
                
                # --------------------------------------------------
                # SPEED CALCULATION
                # Gas - Brake = Effective Throttle
                # 0-30 -> 0 km/h
                # 31-100 -> 1-50 km/h
                # --------------------------------------------------

                raw_throttle = state["throttle"]
                raw_brake = state["brake"]

                # If the gear is neutral, force speed telemetry to zero immediately
                if state["gear"] == "NEUTRAL":
                    calculated_speed = 0
                else:
                    effective_throttle = max(
                        0,
                        raw_throttle - raw_brake
                    )

                    if effective_throttle <= 30:
                        calculated_speed = 0
                    else:
                        calculated_speed = int(
                            1 + ((effective_throttle - 31) / 69.0) * 49
                        )

                # Update dashboard speed
                telemetry["kmh"] = calculated_speed

                # --------------------------------------------------
                # RPM CALCULATION
                # 0 throttle = 0 RPM
                # 1 throttle = 1000 RPM
                # 100 throttle = 3000 RPM
                # --------------------------------------------------

                if raw_throttle == 0:
                    calculated_rpm = 0
                else:
                    calculated_rpm = int(
                        1000 + ((raw_throttle - 1) / 99.0) * 2000
                    )

                state["rpm"] = calculated_rpm
                telemetry["rpm"] = calculated_rpm

                # 4. Gear direction conversion
                direction = 1 if state["gear"] == "DRIVE" else 2 if state["gear"] == "REVERSE" else 0

                data = {
                    "steer": steer_val,
                    "throttle": raw_throttle,
                    "brake": raw_brake,
                    "dir": direction,
                    "button": state["clutch"]
                }
                
                await websocket.send(json.dumps(data))
                connection_status["success_count"] += 1
            except Exception:
                connection_status["fail_count"] += 1
                connection_status["connected"] = False
                telemetry["status"] = "OFFLINE"
        await asyncio.sleep(0.05) # Stable 20Hz update loop

# ---------------- STEERING + PEDALS ----------------
async def read_steering_and_pedals():
    dev = next((evdev.InputDevice(p) for p in evdev.list_devices() if WHEEL_DEVICE_NAME.lower() in evdev.InputDevice(p).name.lower()), None)
    if not dev: return

    caps = dev.capabilities().get(ecodes.EV_ABS, [])
    abs_info = {code: info for code, info in caps}

    AXIS_STEER = ecodes.ABS_X
    AXIS_THROTTLE = ecodes.ABS_Z
    AXIS_BRAKE = ecodes.ABS_RZ
    AXIS_CLUTCH = ecodes.ABS_Y

    steer_min, steer_max = abs_info[AXIS_STEER].min, abs_info[AXIS_STEER].max
    thr_min, thr_max = abs_info[AXIS_THROTTLE].min, abs_info[AXIS_THROTTLE].max
    brk_min, brk_max = abs_info[AXIS_BRAKE].max, abs_info[AXIS_BRAKE].min

    cl_min, cl_max = (0, 255)
    if AXIS_CLUTCH in abs_info: cl_min, cl_max = abs_info[AXIS_CLUTCH].min, abs_info[AXIS_CLUTCH].max

    async for event in dev.async_read_loop():
        if event.type == ecodes.EV_ABS:
            if event.code == AXIS_STEER:
                state["steering_deg"] = normalize_to_degrees(event.value, steer_min, steer_max)
                telemetry["steering"] = state["steering_deg"]
            elif event.code == AXIS_THROTTLE:
                state["throttle"] = normalize_percent(event.value, thr_max, thr_min)
                telemetry["throttle"] = state["throttle"]
            elif event.code == AXIS_BRAKE:
                state["brake"] = normalize_percent(event.value, brk_min, brk_max)
                telemetry["brake"] = state["brake"]
            elif event.code == AXIS_CLUTCH:
                state["clutch"] = normalize_percent(event.value, cl_min, cl_max)

# ---------------- GEAR ----------------
async def read_gear():
    dev = next((evdev.InputDevice(p) for p in evdev.list_devices() if GEAR_DEVICE_NAME.lower() in evdev.InputDevice(p).name.lower()), None)
    if not dev: return

    btns = {300: "G1", 301: "G2", 302: "DRIVE", 303: "REVERSE", 704: "G5", 705: "G6", 706: "REV"}

    async for event in dev.async_read_loop():
        if event.type == ecodes.EV_KEY:
            state["gear"] = btns.get(event.code, "NEUTRAL") if event.value > 0 else "NEUTRAL"
            telemetry["gear"] = state["gear"]

# ---------------- MAIN ----------------
async def main():
    print("[INFO] Starting Background Controller Service...")
    await asyncio.gather(
        connection_manager(),
        read_steering_and_pedals(),
        read_gear(),
        websocket_transmit_task(),
        websocket_receive_task()
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[INFO] Stopped by user.")