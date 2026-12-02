"""
connections/instagram/auth/captcha.py
═══════════════════════════════════════════════════════════════════════════════
Autonomous Gemini Vision CAPTCHA solver for Meta/Instagram text verification.
"""

from __future__ import annotations

import io
import re
from typing import Any, Optional

from ..config import CACHE_INS_DIR, ig_log
from ..utils import speak_native


def solve_text_captcha_with_gemini(page: Any) -> bool:
    """
    Autonomously solves Meta/Instagram text CAPTCHA using Gemini Vision AI.
    Locates the distorted character image, captures a screenshot, queries Gemini Vision,
    auto-fills the input field, and submits the form.
    """
    try:
        cur_url = page.url or ""
        is_captcha = "text_captcha" in cur_url
        if not is_captcha:
            page_text = page.evaluate("() => document.body.innerText || ''").lower()
            if (
                "enter the characters you see" in page_text
                or "make sure that there's a real human" in page_text
            ):
                is_captcha = True

        if not is_captcha:
            return False

        ig_log(
            "Meta text CAPTCHA detected. Initiating autonomous Gemini Vision solver..."
        )
        speak_native(
            "Instagram text verification detected. Solving characters automatically."
        )

        captcha_img = None
        for sel in [
            'img[alt*="captcha" i]',
            'img[src*="captcha" i]',
            "form img",
            'div:has-text("Enter the characters") ~ div img',
            "img",
        ]:
            candidates = page.query_selector_all(sel)
            for c in candidates:
                try:
                    box = c.bounding_box()
                    if box and 120 < box["width"] < 700 and 40 < box["height"] < 300:
                        src = (c.get_attribute("src") or "").lower()
                        alt = (c.get_attribute("alt") or "").lower()
                        if "logo" not in src and "logo" not in alt:
                            captcha_img = c
                            break
                except Exception:
                    continue
            if captcha_img:
                break

        img_bytes: Optional[bytes] = None
        if captcha_img:
            try:
                img_bytes = captcha_img.screenshot()
                page.screenshot(path=str(CACHE_INS_DIR / "ig_captcha_detected.png"))
            except Exception as exc:
                ig_log(f"Captcha element screenshot error: {exc}")

        if not img_bytes:
            try:
                page_png = page.screenshot()
                from PIL import Image
                pim = Image.open(io.BytesIO(page_png))
                w, h = pim.size
                crop_box = (
                    int(w * 0.15),
                    int(h * 0.20),
                    int(w * 0.85),
                    int(h * 0.58),
                )
                cropped = pim.crop(crop_box)
                out_buf = io.BytesIO()
                cropped.save(out_buf, format="PNG")
                img_bytes = out_buf.getvalue()
            except Exception as ex:
                ig_log(f"Page fallback crop error: {ex}")

        if not img_bytes:
            ig_log("Failed to acquire CAPTCHA image bytes.")
            return False

        cleaned_solution = ""
        try:
            from src.speech import gemini
            from google.genai import types as gtypes
            part = gtypes.Part.from_bytes(data=img_bytes, mime_type="image/png")
            prompt = (
                "Analyze this distorted text CAPTCHA image. Extract all alphanumeric characters in exact sequence. "
                "Preserve letter casing (distinguish uppercase vs lowercase). "
                "Ignore visual strike-through lines, horizontal bars, and background distortion noise. "
                "Output ONLY the sequence of characters. Do not include spaces, quotes, punctuation, or explanations."
            )
            raw_solution = gemini.generate_text_response([part, prompt], tier=gemini.SMART)
            cleaned_solution = re.sub(
                r"[^a-zA-Z0-9]", "", (raw_solution or "").strip()
            )
        except Exception as ex:
            ig_log(f"Gemini Vision call failed: {ex}")
            return False

        if not cleaned_solution:
            ig_log(
                "Gemini Vision returned empty characters for CAPTCHA. Requesting new image..."
            )
            gen_new = page.query_selector(
                'a:has-text("Generate new"), button:has-text("Generate new"), div:has-text("Generate new"), span:has-text("Generate new")'
            )
            if gen_new and gen_new.is_visible():
                gen_new.click()
                ig_log("Clicked 'Generate new' CAPTCHA button.")
                page.wait_for_timeout(2000)
            return False

        ig_log(
            f"Gemini Vision decoded CAPTCHA: '{cleaned_solution}'. Auto-typing into form..."
        )
        speak_native("Security characters decoded. Submitting verification.")

        char_input = page.query_selector(
            'input[placeholder*="characters" i], input[placeholder*="Enter" i], input[type="text"]'
        )
        if char_input and char_input.is_visible():
            try:
                char_input.click()
                char_input.fill("")
                char_input.type(cleaned_solution, delay=70)
            except Exception:
                char_input.fill(cleaned_solution)

            page.wait_for_timeout(400)

            cont_btn = page.query_selector(
                'button:has-text("Continue"), div[role="button"]:has-text("Continue"), button[type="submit"], input[type="submit"]'
            )
            if cont_btn and cont_btn.is_visible():
                try:
                    cont_btn.click()
                except Exception:
                    cont_btn.evaluate("el => el.click()")
            else:
                try:
                    char_input.press("Enter")
                except Exception:
                    pass

            ig_log(
                "Submitted solved CAPTCHA characters. Waiting for Instagram verification..."
            )
            page.wait_for_timeout(3000)
            try:
                page.screenshot(path=str(CACHE_INS_DIR / "ig_captcha_submitted.png"))
            except Exception:
                pass
            return True

        return False
    except Exception as exc:
        ig_log(f"solve_text_captcha_with_gemini error: {exc}")
        return False
