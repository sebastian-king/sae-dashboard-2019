"""Run the dashboard against a simulated car, with no CAN hardware.

    python demo.py
"""
import threading
import time

from sae_dashboard.monitor import main, open_bus
from sae_dashboard.simulate import FakeCar

CHANNEL = "demo"

with open_bus(CHANNEL, "virtual") as car_bus, FakeCar(car_bus, rpm=3500.0, speed_kph=64) as car:
    def broadcast_loop():
        while True:
            car.broadcast()
            time.sleep(0.2)

    threading.Thread(target=broadcast_loop, daemon=True).start()
    for mode in ("rpm", "speed", "ecu"):
        print(f"--- {mode} ---")
        main([mode, "--channel", CHANNEL, "--interface", "virtual", "--count", "3"])
