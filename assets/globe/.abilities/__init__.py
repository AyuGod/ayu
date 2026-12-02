"""
assets/globe/.abilities
═══════════════════════════════════════════════════════════════════════════════
Modular Globe Abilities:
  - Live ADS-B Aircraft Tracking (adsb_flights.py)
  - Live Earthquakes & Wildfires (hazards.py)
  - User Double-Tap Saved Places (places.py)
  - FLIR / NVG / CRT Vision Shaders & WebGL2 Overlay Renderer (.ts)
═══════════════════════════════════════════════════════════════════════════════
"""

from .adsb_flights import FlightTracker
from .hazards import HazardTracker
from .places import SavedPlacesManager

__all__ = ["FlightTracker", "HazardTracker", "SavedPlacesManager"]

