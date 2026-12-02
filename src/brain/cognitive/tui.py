"""
A.Y.U. v4.1 Cognitive Engine — User-Friendly Configuration & Operations TUI
═══════════════════════════════════════════════════════════════════════════
Provides a clean, beginner-friendly Terminal User Interface (TUI) for:
  - Step-by-step Quick Setup Wizard for new users.
  - Fine-tuning the 3 Master Settings (Focus Strictness, Alert Budget, Privacy Shield).
  - Inspecting live connected apps and channel health (WhatsApp, Instagram, Discord).
  - Reviewing open commitments, promises, and deadline timers.
  - 2-Minute Daily Review to rate filtered alerts.
  - Saving configuration and restoring factory defaults.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from brain.cognitive.core.config import get_cognitive_config
from brain.cognitive.core.knobs import UserKnobs
from brain.cognitive.core.engine import CognitiveEngineV3, get_cognitive_engine
from brain.cognitive.memory.commitment_engine import CommitmentType
from brain.cognitive.ports import CallWatcherPort


# ==============================================================================
# 1. WINDOWS VIRTUAL TERMINAL ANSI ENABLER & STYLING
# ==============================================================================
def _enable_windows_vt() -> bool:
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return True
    except Exception:
        pass
    return False


_VT_OK = _enable_windows_vt()


class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    UNDERLINE = "\033[4m"

    # Colors
    BLACK = "\033[30m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    GRAY = "\033[90m"


def bold(s: str) -> str:
    return f"{C.BOLD}{s}{C.RESET}"


def cyan(s: str) -> str:
    return f"{C.CYAN}{s}{C.RESET}"


def green(s: str) -> str:
    return f"{C.GREEN}{s}{C.RESET}"


def yellow(s: str) -> str:
    return f"{C.YELLOW}{s}{C.RESET}"


def red(s: str) -> str:
    return f"{C.RED}{s}{C.RESET}"


def magenta(s: str) -> str:
    return f"{C.MAGENTA}{s}{C.RESET}"


def gray(s: str) -> str:
    return f"{C.GRAY}{s}{C.RESET}"


def dim(s: str) -> str:
    return f"{C.DIM}{s}{C.RESET}"


def clear_screen() -> None:
    subprocess.run("cls" if os.name == "nt" else "clear", shell=True, check=False)


def badge(label: str, color_fn=cyan) -> str:
    return f"{C.DIM}[{C.RESET}{C.BOLD}{color_fn(label)}{C.RESET}{C.DIM}]{C.RESET}"


# ==============================================================================
# 2. TUI CONTROLLER CLASS
# ==============================================================================
class CognitiveTUI:
    """
    Clean, user-centric configuration and operations dashboard for A.Y.U.
    """

    def __init__(self, db_path: Optional[str] = None, call_watcher: Optional[CallWatcherPort] = None):
        cfg = get_cognitive_config()
        self.db_path = db_path or str(cfg.db_path or "cognitive.db")
        self.knobs = UserKnobs.load_from_file(cfg.config_file)
        self._engine: Optional[CognitiveEngineV3] = None
        self._call_watcher = call_watcher

    @property
    def engine(self) -> CognitiveEngineV3:
        if self._engine is None:
            self._engine = get_cognitive_engine(db_path=self.db_path)
            self._engine.configure_knobs(self.knobs)
        return self._engine

    def run(self) -> None:
        """Main event loop of the configuration TUI."""
        while True:
            clear_screen()
            self._render_header()
            self._render_dashboard()
            self._render_menu()

            choice = input(f"\n {cyan('➜')} Select option [0-7]: ").strip()
            if choice == "0":
                clear_screen()
                print(f"\n {green('✔')} Exited A.Y.U. Cognitive Engine Dashboard. All settings active.\n")
                break
            elif choice == "1":
                self._screen_quick_wizard()
            elif choice == "2":
                self._screen_configure_knobs()
            elif choice == "3":
                self._screen_connected_apps()
            elif choice == "4":
                self._screen_commitments()
            elif choice == "5":
                self._screen_uplift_review()
            elif choice == "6":
                self._screen_view_logs()
            elif choice == "7":
                self._screen_save_and_reset()
            else:
                input(f"\n {yellow('▲')} Invalid selection. Press [Enter] to try again...")

    # ──────────────────────────────────────────────────────────────────────────
    # DASHBOARD RENDERING
    # ──────────────────────────────────────────────────────────────────────────
    def _render_header(self) -> None:
        print(f"{C.CYAN}╔════════════════════════════════════════════════════════════════════════════════════════╗{C.RESET}")
        print(f"{C.CYAN}║{C.RESET}         {C.BOLD}{C.WHITE}A.Y.U. COGNITIVE CHIEF OF STAFF — USER DASHBOARD & CONTROL CENTER{C.RESET}         {C.CYAN}║{C.RESET}")
        print(f"{C.CYAN}║{C.RESET}         {C.DIM}Attention Protection • Smart Commitment Tracking • Cross-App Intelligence{C.RESET}        {C.CYAN}║{C.RESET}")
        print(f"{C.CYAN}╚════════════════════════════════════════════════════════════════════════════════════════╝{C.RESET}")

    def _scan_live_system(self) -> Dict[str, Any]:
        """Auto-scans active MGC daemon, running bridge processes, and configured sources."""
        import psutil

        info: Dict[str, Any] = {
            "mgc_daemon_pid": None,
            "sources": {},
            "android_online": False,
        }

        # 1. Scan running system processes dynamically for MGC / bridge processes
        for p in psutil.process_iter(["name", "cmdline", "pid"]):
            try:
                cmd = " ".join(p.info["cmdline"] or []).lower()
                if "run_mgc" in cmd or "mgc.server" in cmd or "mgc serve" in cmd:
                    info["mgc_daemon_pid"] = p.info["pid"]
            except Exception:
                pass

        # 2. Scan MGC Registry for real source configurations
        try:
            from mgc.core import Registry
            reg = Registry()
            reg.reload_all()
            for name, s in reg.sources.items():
                info["sources"][name] = {
                    "type": s.type,
                    "status": s.status,
                    "problems": s.problems,
                }
        except Exception:
            pass

        # 3. Check Phone Bridge heartbeat for Android companion
        try:
            cov = self.engine.get_coverage_status()
            mobile = cov.get("whatsapp_mobile")
            if mobile:
                if hasattr(mobile, "last_heartbeat_ts"):
                    hb = float(getattr(mobile, "last_heartbeat_ts", 0.0))
                    if hb > 0 and (time.time() - hb) < 300:
                        info["android_online"] = True
                elif isinstance(mobile, str) and mobile in ("ONLINE", "DEGRADED"):
                    info["android_online"] = True
        except Exception:
            pass

        return info

    def _render_dashboard(self) -> None:
        focus_desc = (
            "Casual / Chatty (Notify on discussions & FYIs)" if self.knobs.focus_strictness <= 0.35 else
            "Balanced Work (Filter small talk, alert for tasks & blockers)" if self.knobs.focus_strictness <= 0.75 else
            "Deep Focus (Emergency SOS & critical blockers only)"
        )
        focus_color = green if self.knobs.focus_strictness <= 0.40 else (yellow if self.knobs.focus_strictness <= 0.75 else red)

        # Real-time scan of live MGC daemon and processes
        live = self._scan_live_system()
        mgc_pid = live["mgc_daemon_pid"]
        srcs = live["sources"]

        mgc_badge = green(f"ONLINE (PID {mgc_pid})") if mgc_pid else yellow("STANDBY (Offline)")
        stream_badges = []
        for s_name, s_meta in sorted(srcs.items())[:4]:
            st = green("ONLINE") if s_meta.get("status") == "active" else gray("STANDBY")
            stream_badges.append(f"{s_name}: {st}")
        if live["android_online"]:
            stream_badges.append(f"mobile: {green('ONLINE')}")
        streams_str = " │ ".join(stream_badges) if stream_badges else gray("No MGC sources discovered yet")

        print(f"\n{C.BOLD}┌─ 🎛️  CURRENT WORKSPACE PROFILE & ENGINE STATUS ────────────────────────────────────────┐{C.RESET}")
        print(f"│  {C.BOLD}Work Style Mode:{C.RESET}       {focus_color(f'{self.knobs.focus_strictness:.2f}')} — {focus_color(focus_desc)}")
        print(f"│  {C.BOLD}Alert Limit:{C.RESET}           {cyan(f'{self.knobs.hourly_budget_max}')} alerts/hour max {dim('(Extra routine chatter is saved for breaks)')}")
        print(f"│  {C.BOLD}Privacy Shield:{C.RESET}        {magenta(self.knobs.privacy_mode)} {dim('(Local secret scrubbing for cards/phone/passwords)')}")
        print(f"│  {C.BOLD}MGC Daemon:{C.RESET}            {mgc_badge} {dim('• Cognitive Ingress Tap Attached')}")
        print(f"│  ──────────────────────────────────────────────────────────────────────────────│")
        print(f"│  {C.BOLD}Live Streams:{C.RESET}          {streams_str}")
        print(f"│  {C.DIM}Storage:{C.RESET}               {Path(self.db_path).name} (Encrypted Cold Archive & Memory Vault)")
        print(f"{C.BOLD}└────────────────────────────────────────────────────────────────────────────────┘{C.RESET}")

    def _render_menu(self) -> None:
        print(f"\n{C.BOLD}┌─ 🧭 MAIN MENU ────────────────────────────────────────────────────────────────────────┐{C.RESET}")
        print(f"│  {green('[1]')} {bold('🚀 Quick Setup Wizard (Recommended for New Users)')}   {dim('Guided 3-step setup in plain English')} │")
        print(f"│  {cyan('[2]')} {bold('🎛️  Fine-Tune 3 Master Settings')}                      {dim('Adjust Work Mode, Budget & Privacy')}   │")
        print(f"│  {cyan('[3]')} {bold('📡 Connected Apps & Platform Health')}                 {dim('Inspect WhatsApp, Instagram, & Discord')}│")
        print(f"│  {cyan('[4]')} {bold('📋 Commitments & Deadlines Tracker')}                  {dim('Review promises & tasks from your chats')}│")
        print(f"│  {cyan('[5]')} {bold('🌅 Daily Review (What Was Filtered Today)')}           {dim('1-click feedback on today filtered items')}│")
        print(f"│  {cyan('[6]')} {bold('📜 View Activity Logs (.ayu/logs/cognitive.jsonl)')}  {dim('Inspect real-time decision logs')}        │")
        print(f"│  {cyan('[7]')} {bold('💾 Save Settings / Reset to Defaults')}                {dim('Persist config or restore defaults')}    │")
        print(f"│  {yellow('[0]')} {bold('🚪 Exit Dashboard')}                                                                 │")
        print(f"{C.BOLD}└───────────────────────────────────────────────────────────────────────────────────────┘{C.RESET}")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 1: GUIDED NEW USER SETUP WIZARD
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_quick_wizard(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}🚀 QUICK SETUP WIZARD — 3 SIMPLE STEPS TO CONFIGURE YOUR AI{C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        print("Welcome to A.Y.U.! Let's tailor the AI to your personal working style in under a minute.\n")

        # Step 1: Work Style
        print(f"{bold('STEP 1: What is your primary daily work style?')}")
        print(f"  {yellow('[1]')} {bold('Balanced Work (Recommended)')}")
        print(f"      Filters out casual small talk & memes, but alerts you for real tasks, deliverables,")
        print(f"      client requests, and blockers. Perfect for day-to-day productive work.")
        print(f"  {red('[2]')} {bold('Deep Focus (Maximum Quiet)')}")
        print(f"      Silences almost everything. Only true critical emergencies, server outages, and")
        print(f"      imminent deadlines break through. Ideal for coding sprints, writing, or studying.")
        print(f"  {green('[3]')} {bold('Stay Responsive (Light Filter)')}")
        print(f"      Alerts you freely for general discussions, questions, and team updates.")
        print(f"      Best for managers, coordinators, or when on-call.")

        s1 = input(f"\n  Choose your work style [1-3, default=1]: ").strip()
        new_focus = 0.60
        if s1 == "2":
            new_focus = 0.85
        elif s1 == "3":
            new_focus = 0.30

        # Step 2: Interruption Budget
        print(f"\n{bold('STEP 2: How many non-emergency notification cards do you want per hour?')}")
        print(f"  When extra messages arrive, A.Y.U. does not discard them—it saves them neatly into a")
        print(f"  'Digest Store' that you can review during coffee breaks or at the end of the day.")
        print(f"  • {cyan('[1]')} 2 alerts/hour  (Quiet, maximum concentration)")
        print(f"  • {cyan('[2]')} 3 alerts/hour  (Recommended standard)")
        print(f"  • {cyan('[3]')} 5 alerts/hour  (Frequent updates)")

        s2 = input(f"\n  Choose hourly notification limit [1-3, default=2]: ").strip()
        new_budget = 3
        if s2 == "1":
            new_budget = 2
        elif s2 == "3":
            new_budget = 5

        # Step 3: Privacy
        print(f"\n{bold('STEP 3: Privacy & Security Level')}")
        print(f"  • {cyan('[1]')} {bold('Hybrid Shield (Recommended)')}")
        print(f"      All passwords, credit cards, UPI IDs, Aadhaar/PAN, and phone numbers are scrubbed")
        print(f"      locally on your computer before any AI processing.")
        print(f"  • {green('[2]')} {bold('Strict Local')}")
        print(f"      100% on-device. No external cloud calls under any condition.")

        s3 = input(f"\n  Choose privacy level [1-2, default=1]: ").strip()
        new_privacy = "HYBRID" if s3 != "2" else "STRICT_LOCAL"

        # Apply settings
        self.knobs = UserKnobs(
            focus_strictness=new_focus,
            hourly_budget_max=new_budget,
            privacy_mode=new_privacy,
        )
        saved = self.knobs.save_to_file()
        self.engine.configure_knobs(self.knobs)

        print(f"\n{C.GREEN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {bold('✔ ALL SET! YOUR PROFILE HAS BEEN CONFIGURED & SAVED:')}")
        print(f"  • Mode:             {green(f'{new_focus:.2f}')} ({'Deep Focus' if new_focus > 0.7 else 'Balanced Work' if new_focus > 0.4 else 'Responsive'})")
        print(f"  • Max Alerts/Hour:  {cyan(str(new_budget))}")
        print(f"  • Privacy:          {magenta(new_privacy)}")
        print(f"  • Target Config:    {saved}")
        print(f"{C.GREEN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")

        input(f"\n {cyan('➜')} Press [Enter] to return to the main dashboard...")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 2: FINE-TUNE SETTINGS (ADVANCED KNOBS)
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_configure_knobs(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}🎛️  FINE-TUNE ENGINE KNOBS (Custom Settings){C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        print(f"{bold('1. Focus Strictness (κ):')} Controls how high the threshold is to interrupt you.")
        print(f"   Current: {yellow(f'{self.knobs.focus_strictness:.2f}')}  (Range: 0.00 = Everything passes, 1.00 = Absolute lock)")
        opt1 = input(f"   Enter new focus strictness [0.00 to 1.00, Enter=keep]: ").strip()
        new_focus = self.knobs.focus_strictness
        if opt1:
            try:
                new_focus = max(0.0, min(1.0, float(opt1)))
            except ValueError:
                print("   Invalid input. Keeping current value.")

        print(f"\n{bold('2. Hourly Alert Budget (B):')} Maximum non-emergency alerts permitted per hour.")
        print(f"   Current: {cyan(str(self.knobs.hourly_budget_max))} alerts/hour  (Range: 1 to 8)")
        opt2 = input(f"   Enter new hourly limit [1 to 8, Enter=keep]: ").strip()
        new_budget = self.knobs.hourly_budget_max
        if opt2:
            try:
                new_budget = max(1, min(8, int(opt2)))
            except ValueError:
                pass

        print(f"\n{bold('3. Privacy Shield Mode:')}")
        print(f"   Current: {magenta(self.knobs.privacy_mode)}")
        print(f"   [1] HYBRID (Local Scrubber + Cloud AI)")
        print(f"   [2] STRICT_LOCAL (100% on-device only)")
        opt3 = input(f"   Select option [1-2, Enter=keep]: ").strip()
        new_mode = self.knobs.privacy_mode
        if opt3 == "1":
            new_mode = "HYBRID"
        elif opt3 == "2":
            new_mode = "STRICT_LOCAL"

        self.knobs = UserKnobs(
            focus_strictness=new_focus,
            hourly_budget_max=new_budget,
            privacy_mode=new_mode,
        )
        saved = self.knobs.save_to_file()
        self.engine.configure_knobs(self.knobs)
        print(f"\n {green('✔')} Settings updated and saved to {saved.name}.")

        input(f"\n {cyan('➜')} Press [Enter] to return...")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 3: CONNECTED APPS & PLATFORM HEALTH
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_connected_apps(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}📡 CONNECTED MESSAGING APPS & PLATFORM HEALTH (Live MGC Scan){C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        print("A.Y.U. actively scans the running MGC daemon, background bridges, and connected streams.\n")

        live = self._scan_live_system()
        mgc_pid = live["mgc_daemon_pid"]
        srcs = live["sources"]

        rows = []
        if mgc_pid:
            rows.append(("MGC Gateway Core", "Background Daemon", green("ONLINE"), f"Active on PID {mgc_pid} • Cognitive tap attached"))
        else:
            rows.append(("MGC Gateway Core", "Background Daemon", yellow("STANDBY"), "Daemon offline. Run: mgc serve"))

        if srcs:
            for name, meta in sorted(srcs.items()):
                stype = str(meta.get("type", "source")).upper()
                sstatus = str(meta.get("status", "standby")).lower()
                badge_st = green("ONLINE") if sstatus == "active" else gray("STANDBY")
                probs = ", ".join(meta.get("problems", [])) or ("Configured & streaming" if sstatus == "active" else "Awaiting configuration")
                rows.append((name, stype, badge_st, probs[:50]))
        else:
            rows.append(("No Sources Yet", "Auto-Discovery", gray("STANDBY"), "Run `mgc scan` in your workspace"))

        if live["android_online"]:
            rows.append(("Mobile Bridge", "Companion Bridge", green("ONLINE"), "Active companion heartbeat (< 300s)"))

        print(f"┌─ PLATFORM ────────────┬─ CONNECTION TYPE ──┬─ STATUS ───────┬─ DETAILS ──────────────────────────────────────────┐")
        for plat, conn, st_widget, det in rows:
            print(f"│  {plat:<20} │ {conn:<18} │ {st_widget:<22} │ {det:<50}│")
        print(f"└───────────────────────┴────────────────────┴────────────────┴────────────────────────────────────────────────────┘")

        if not mgc_pid:
            print(f"\n {yellow('▲')} {bold('MGC Daemon is currently offline.')} Run {cyan('mgc serve')} or {cyan('python run_mgc.py')} to activate streams.")
        else:
            print(f"\n {green('✔')} {bold('MGC Gateway Daemon is active and streaming messages')} into the cognitive tap.")

        input(f"\n {cyan('➜')} Press [Enter] to return...")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 4: COMMITMENTS & DEADLINES TRACKER
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_commitments(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}📋 ACTIVE COMMITMENTS & DEADLINES TRACKER{C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        print("When you tell someone \"I'll send the deck tomorrow morning\" or a colleague asks for a review,")
        print("A.Y.U. automatically extracts the promise, calculates the deadline, and tracks it here.\n")

        commitments = self.engine.get_open_commitments()
        if not commitments:
            print(f" {gray('● No pending commitments currently active.')}\n")
            print(f" How to create one:")
            print(f" • Reply in any chat: \"Kal subah 10 baje tak bhej dunga\" (AI catches it automatically).")
            print(f" • Or add one manually below.")
        else:
            print(f"┌─ TYPE ───────────────┬─ COUNTERPARTY ────┬─ DUE IN ─────┬─ TITLE ────────────────────────┐")
            for c in commitments:
                due_in_h = (c.due_ts - time.time()) / 3600.0
                due_str = f"{due_in_h:.1f}h" if due_in_h > 0 else red("OVERDUE")
                type_color = cyan if c.commitment_type == CommitmentType.SELF_PROMISE else yellow
                print(f"│  {type_color(f'{c.commitment_type.value:<19}')} │ {c.counterparty:<17} │ {due_str:<12} │ {c.title[:30]:<31}│")
            print(f"└──────────────────────┴───────────────────┴──────────────┴────────────────────────────────┘")

        print(f"\n{bold('Options:')}")
        print(f"  {cyan('[1]')} Add a commitment / task manually")
        print(f"  {gray('[Enter]')} Return to main menu")

        act = input(f"\n Select option: ").strip()
        if act == "1":
            title = input(" Enter task or promise title: ").strip() or "Review backend PR"
            cparty = input(" For whom (counterparty/colleague): ").strip() or "Colleague"
            try:
                hrs = float(input(" Due in how many hours? [default 4.0]: ").strip() or "4.0")
            except ValueError:
                hrs = 4.0
            self.engine.create_commitment(
                title=title,
                commitment_type=CommitmentType.SELF_PROMISE,
                counterparty=cparty,
                due_offset_hours=hrs,
            )
            print(f"\n {green('✔')} Commitment tracked! Due in {hrs:.1f} hours.")
            time.sleep(1.0)

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 5: 2-MINUTE DAILY REVIEW (FILTERED MESSAGES)
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_uplift_review(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}🌅 2-MINUTE DAILY REVIEW — WHAT WAS FILTERED TODAY{C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        print("A.Y.U. collects borderline messages that were quieted during deep focus today.")
        print("Your quick 1-tap rating helps the AI personalize exactly to your taste without annoying you.\n")

        cards = self.engine.get_daily_uplift_review()
        if not cards:
            print(f" {green('✔ No pending review items right now!')}\n")
            print(" Whenever messages are filtered during focused work, any borderline items will appear")
            print(" right here for your quick evening check-in.")
        else:
            rating_map = {"1": "HELPFUL", "2": "GOOD_IN_DIGEST", "3": "NOISE"}
            for idx, c in enumerate(cards, 1):
                print(f"{bold(f'Item {idx}/{len(cards)}:')}")
                print(f"  Title:    {c.title}")
                print(f"  Snippet:  {dim(c.content[:80])}")
                print(f"  Options:  {cyan('[1] Ping Me Next Time')}  {green('[2] Good In Digest')}  {red('[3] Noise / Mute')}")
                ans = input(f"  Rate item {idx} [1/2/3 or Enter to skip]: ").strip()
                if ans in rating_map:
                    try:
                        self.engine.record_user_feedback(c.decision_id, rating_map[ans])
                        print(f"  {green('✔')} Recorded feedback: {rating_map[ans]}\n")
                    except Exception as exc:
                        print(f"  {yellow('▲')} Feedback skipped: {exc}\n")

        input(f"\n {cyan('➜')} Press [Enter] to return...")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 6: VIEW COGNITIVE ACTIVITY LOGS (.ayu/logs/cognitive.jsonl)
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_view_logs(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}📜 LIVE COGNITIVE ACTIVITY LOGS — .ayu/logs/cognitive.jsonl{C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        try:
            from brain.cognitive.watcher import get_cognitive_watcher
            watcher = get_cognitive_watcher()
            recent = watcher.tail(15)

            if not recent:
                print(f" {dim('No events logged yet. Events will record as chat turns and engine ticks occur.')}\n")
                print(f" Target Log File: {dim(str(watcher.path))}")
            else:
                print(f" Showing last {len(recent)} events from {dim(str(watcher.path))}:\n")
                for rec in recent:
                    ts_str = rec.get("datetime", "")[11:19]
                    ev = rec.get("event", "EVENT")
                    data = rec.get("data", {})
                    lvl = rec.get("level", "INFO")
                    color_fn = yellow if lvl == "WARNING" else (red if lvl == "ERROR" else cyan)
                    data_str = str(data)
                    if len(data_str) > 85:
                        data_str = data_str[:82] + "..."
                    print(f"  [{dim(ts_str)}] {color_fn(bold(f'{ev:<20}'))} {dim(data_str)}")

            print(f"\n {bold('Options:')}")
            print(f"  {cyan('[1]')} Live stream in terminal (auto-refreshes on new events, Ctrl+C to stop)")
            print(f"  {gray('[Enter]')} Return to main menu")

            sub = input(f"\n Select option: ").strip()
            if sub == "1":
                clear_screen()
                watcher.stream_cli(follow=True)
        except Exception as e:
            print(f" {red('Error viewing logs:')} {e}")
            input(f"\n Press [Enter] to return...")

    # ──────────────────────────────────────────────────────────────────────────
    # SCREEN 7: SAVE & RESET CONFIGURATION
    # ──────────────────────────────────────────────────────────────────────────
    def _screen_save_and_reset(self) -> None:
        clear_screen()
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}")
        print(f"  {C.BOLD}{C.WHITE}💾 PERSISTENCE & CONFIGURATION RESET{C.RESET}")
        print(f"{C.CYAN}════════════════════════════════════════════════════════════════════════════════════════{C.RESET}\n")

        cfg_path = UserKnobs.default_config_path()
        print(f"Configuration target: {cfg_path}\n")

        print(f"  {cyan('[1]')} Save current settings to disk ({cfg_path.name})")
        print(f"  {yellow('[2]')} Reset settings to factory defaults (Balanced Work, 3 alerts/hour, Hybrid)")
        print(f"  {gray('[Enter]')} Return to main menu")

        opt = input(f"\n Choose action: ").strip()
        if opt == "1":
            p = self.knobs.save_to_file()
            print(f"\n {green('✔')} Successfully saved to {p}")
            time.sleep(1.0)
        elif opt == "2":
            self.knobs = UserKnobs()
            p = self.knobs.save_to_file()
            self.engine.configure_knobs(self.knobs)
            print(f"\n {yellow('✔')} Reset to factory defaults.")
            time.sleep(1.0)


# ==============================================================================
# 3. CLI ENTRY POINT
# ==============================================================================
def main(call_watcher: Optional[CallWatcherPort] = None) -> None:
    if call_watcher is not None:
        try:
            call_watcher.start()
        except Exception:
            pass

    try:
        tui = CognitiveTUI(call_watcher=call_watcher)
        tui.run()
    finally:
        if call_watcher is not None:
            try:
                call_watcher.stop()
            except Exception:
                pass


if __name__ == "__main__":
    main()
