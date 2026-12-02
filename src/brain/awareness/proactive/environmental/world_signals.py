"""
src/brain/awareness/proactive/environmental/world_signals.py
═══════════════════════════════════════════════════════════════════════════════
Environmental, Weather, Hazard & NASA Satellite Signal Producer.
Uses `globe_weather_hooks` & `user_and_focus_hooks` with rate-limited background
checks so there is zero blocking on the hot audio loop.
"""

from __future__ import annotations

import time
from typing import List, Optional

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
)
from brain.awareness.proactive.hooks.globe_weather_hooks import (
    fetch_approaching_satellites,
    fetch_local_weather,
    fetch_nearby_hazards,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_location


class EnvironmentalWorldSignals:
    """Monitors local weather changes, nearby earthquakes/storms, and approaching satellites."""

    def __init__(self, *, check_interval_s: float = 900.0, hazard_radius_km: float = 400.0) -> None:
        self.check_interval_s = check_interval_s
        self.hazard_radius_km = hazard_radius_km
        self._last_checked_ts: float = 0.0
        self._seen_hazard_ids: set[str] = set()

    def poll(
        self,
        sit: SituationSnapshot,
        *,
        now: Optional[float] = None,
        allow_network: bool = True,
    ) -> List[ProactiveEvent]:
        curr = time.time() if now is None else now
        if not allow_network or (curr - self._last_checked_ts) < self.check_interval_s:
            return []
        self._last_checked_ts = curr

        events: List[ProactiveEvent] = []
        loc = safe_get_user_location()
        lat = loc.get("lat")
        lon = loc.get("lon")
        city = str(loc.get("city") or "").strip()

        # 1. Local Weather & Rain/Storm Shift
        if lat is not None and lon is not None:
            wx = fetch_local_weather(float(lat), float(lon), city=city)
            if wx.get("ok") and (wx.get("severe_weather") or wx.get("rain_likely")):
                is_sev = bool(wx.get("severe_weather"))
                place_str = city or "your area"
                prob = wx.get("next_6h_precip_prob_max", 0)
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.ENVIRONMENTAL,
                        event_type="SEVERE_WEATHER_OR_RAIN",
                        title=f"Weather heads-up for {place_str}",
                        message=(
                            f"Severe weather conditions detected near {place_str} ({wx.get('wind_kmh')} km/h wind)."
                            if is_sev
                            else f"Rain looks likely in {place_str} soon (up to {prob}% chance in the next few hours)."
                        ),
                        severity=0.78 if is_sev else 0.45,
                        urgency=0.75 if is_sev else 0.40,
                        confidence=0.85,
                        dedup_key=f"env:wx:{place_str.lower()}:{'sev' if is_sev else 'rain'}",
                        ttl_s=3600.0,
                        requires_breakpoint=not is_sev,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        metadata=wx,
                        created_at=curr,
                    )
                )

            # 2. Nearby USGS Earthquakes / NASA EONET Wildfires / Cyclones
            hz = fetch_nearby_hazards(float(lat), float(lon), radius_km=self.hazard_radius_km)
            for item in (hz.get("nearby") or [])[:2]:
                hid = str(item.get("id") or item.get("title") or "")
                if hid and hid not in self._seen_hazard_ids:
                    self._seen_hazard_ids.add(hid)
                    dist = item.get("distance_km", "?")
                    mag = float(item.get("mag", 0.0) or 0.0)
                    events.append(
                        ProactiveEvent(
                            pov=ProactivePOV.ENVIRONMENTAL,
                            event_type="NEARBY_HAZARD_ALERT",
                            title=f"Nearby {item.get('category', 'hazard').title()}: {item.get('title')}",
                            message=f"{item.get('title')} reported ~{dist} km away (UTC {item.get('time_utc', '')}).",
                            severity=0.88 if mag >= 5.5 else 0.65,
                            urgency=0.82 if mag >= 5.5 else 0.58,
                            confidence=0.90,
                            dedup_key=f"env:hazard:{hid}",
                            ttl_s=3600.0,
                            requires_breakpoint=(mag < 5.5),
                            min_tier=ModalityTier.HUD_WHISPER,
                            max_tier=ModalityTier.URGENT_VOICE_INTERRUPT if mag >= 5.8 else ModalityTier.SOFT_VOICE_NUDGE,
                            metadata=item,
                            created_at=curr,
                        )
                    )

        # 3. Approaching NASA Satellite curiosity pass (surface only passively if Globe/Research active)
        if city and (sit.screen.category == "RESEARCH" or "globe" in sit.screen.window_title.lower()):
            sats = fetch_approaching_satellites(city)
            approaching = [s for s in (sats.get("satellites") or []) if s.get("approaching")]
            if approaching:
                top = approaching[0]
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.ENVIRONMENTAL,
                        event_type="SATELLITE_PASS_ALERT",
                        title=f"{top['name']} approaching {city}",
                        message=f"NASA satellite {top['name']} is currently approaching within ~{top.get('closest_upcoming_km')} km of {city}.",
                        severity=0.35,
                        urgency=0.45,
                        confidence=0.88,
                        dedup_key=f"env:sat:{top['id']}",
                        ttl_s=900.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.ORB_AURA_PULSE,
                        max_tier=ModalityTier.HUD_WHISPER,
                        metadata=top,
                        created_at=curr,
                    )
                )

        return events


__all__ = ["EnvironmentalWorldSignals"]
