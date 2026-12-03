#!/usr/bin/env python3
"""
scripts/capture_chat_ss.py
Captures a high-resolution screenshot of the A.Y.U. Holo Orb Dashboard
showcasing the Neural Chat Panel with:
1. User & AI speech transcriptions.
2. Centered inline tool execution lines.
3. Doubt Clarifier ("AI is Questioning") card with small input field and candidate chips.
"""

import os
import sys
from pathlib import Path

# Add project root to sys.path so src.core.config can be imported
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.core.config import DASHBOARD_TS_DIR

if str(DASHBOARD_TS_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_TS_DIR))
from window import DashWindow  # type: ignore[import-not-found]

ARTIFACT_DIR = Path(r"C:\Users\theay\.gemini\antigravity\brain\47ccc3e1-a2ec-4d01-bf2f-cfd671b5ebe7")
SCREENSHOT_PATH = ARTIFACT_DIR / "dashboard_chat_panel_ss.png"


def run_capture():
    app = QApplication.instance() or QApplication(sys.argv)

    window = DashWindow(use_server=True, start_speech=False)
    window.resize(1360, 840)
    window.show()

    def on_page_ready():
        # Inject realistic showcase elements into chat panel
        js_code = """
        (function() {
            // Open chat panel
            const chatPanel = document.getElementById('chat-panel');
            if (chatPanel) {
                chatPanel.classList.remove('collapsed');
            }
            const dockBtnChat = document.getElementById('dock-btn-chat');
            if (dockBtnChat) {
                dockBtnChat.classList.add('active');
            }

            if (window.chatManager) {
                // Clear initial placeholder for clean presentation
                const container = document.getElementById('chat-messages');
                if (container) container.innerHTML = '';

                // 1. Initial greeting
                window.chatManager.appendAiMessage("Neural link active. Systems nominal. How can I assist you, Operator?", false, true, "12:44:02");

                // 2. User speech request
                window.chatManager.appendUserMessage("Can you open the backup folder and inspect recent files?", "12:44:10");

                // 3. Centered inline tool execution (Running)
                window.chatManager.appendToolLine("open_directory", "running", "{path: 'ayu'}", "", "");

                // 4. Doubt Clarifier Question Card ("AI is Questioning")
                window.chatManager.showDoubtQuestionCard({
                    id: "doubt_demo_4415",
                    question: "Did you mean 'A.Y.U.bkp' or 'A.Y.U'?",
                    original_target: "ayu",
                    suggested_target: "A.Y.U.bkp",
                    entity_type: "DIRECTORY",
                    candidates: [
                        ["A.Y.U.bkp", 0.96],
                        ["A.Y.U", 0.91]
                    ]
                });

                // 5. Centered inline tool completion
                window.chatManager.appendToolLine("open_directory", "finished", "", "0.24s", "{status: 'success'}");

                // 6. AI response
                window.chatManager.appendAiMessage("I have located 'A.Y.U.bkp', verified its contents, and permanently vaccinated this alias into experiential learning memory.", false, true, "12:44:18");
            }
        })();
        """
        window.web_view.page().runJavaScript(js_code)

        def take_grab():
            ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
            pixmap = window.grab()
            pixmap.save(str(SCREENSHOT_PATH), "PNG")
            print(f"[SCREENSHOT] Saved to: {SCREENSHOT_PATH} ({os.path.getsize(SCREENSHOT_PATH)} bytes)")
            QTimer.singleShot(500, app.quit)

        # Allow WebEngine 2.5 seconds to render HTML/CSS and WebGL orb shaders
        QTimer.singleShot(2500, take_grab)

    # Allow embedded server and page to load initial HTML
    QTimer.singleShot(1800, on_page_ready)

    app.exec()


if __name__ == "__main__":
    run_capture()

