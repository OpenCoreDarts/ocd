package org.opendart.board.web

/**
 * The app is already fullscreen, so the trainer's own Fullscreen button (`#fs-toggle` in
 * `trainer/ui/index.html`) and its one-time "Tap for fullscreen" hint do nothing useful here.
 * One style rule hides the button; one storage key (the page's own "hint seen" flag) keeps the
 * hint from showing. Both fail soft: if the trainer renames either, the button is simply back.
 * A test reads the trainer source and fails when the id or the key is gone.
 *
 * The trainer hides the button itself when it sees the app's user agent
 * ([BoardWebView.UA_TOKEN]). This script is only still here for boards on an older trainer and
 * can be deleted once none is left.
 */
object InAppPage {
    const val HIDE_ID: String = "fs-toggle"
    const val HINT_SEEN_KEY: String = "dt-fs-hint-seen"

    const val JS: String = """
        (function () {
          try { localStorage.setItem("dt-fs-hint-seen", "1"); } catch (e) {}
          function hide() {
            var root = document.head || document.documentElement;
            if (!root) return false;
            if (document.getElementById("ocd-board-in-app")) return true;
            var style = document.createElement("style");
            style.id = "ocd-board-in-app";
            style.textContent = "#fs-toggle{display:none!important}";
            root.appendChild(style);
            return true;
          }
          if (!hide()) document.addEventListener("DOMContentLoaded", hide);
        })();
    """
}
