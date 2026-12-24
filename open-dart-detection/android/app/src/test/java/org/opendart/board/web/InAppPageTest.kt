package org.opendart.board.web

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.mozilla.javascript.Context as RhinoContext

class InAppPageTest {
    private val page = """
        var stored = {};
        var localStorage = { setItem: function (k, v) { stored[k] = v; } };
        var appended = [];
        var listeners = [];
        var head = { appendChild: function (el) { appended.push(el); } };
        var document = {
          head: null,
          documentElement: null,
          createElement: function (tag) { return { tag: tag }; },
          getElementById: function (id) {
            for (var i = 0; i < appended.length; i++) if (appended[i].id === id) return appended[i];
            return null;
          },
          addEventListener: function (name, fn) { listeners.push(fn); }
        };
    """

    private fun <T> js(block: (RhinoContext, org.mozilla.javascript.Scriptable) -> T): T {
        val cx = RhinoContext.enter()
        cx.optimizationLevel = -1
        try {
            val scope = cx.initStandardObjects()
            cx.evaluateString(scope, page, "page", 1, null)
            return block(cx, scope)
        } finally {
            RhinoContext.exit()
        }
    }

    @Test fun the_script_hides_the_fullscreen_button_once_and_marks_the_hint_seen() {
        js { cx, scope ->
            cx.evaluateString(scope, "document.head = head;", "ready", 1, null)
            cx.evaluateString(scope, InAppPage.JS, "inapp", 1, null)
            cx.evaluateString(scope, InAppPage.JS, "inapp-again", 1, null)
            assertEquals(1.0, (cx.evaluateString(scope, "appended.length", "n", 1, null) as Number).toDouble(), 0.0)
            assertEquals(
                "#${InAppPage.HIDE_ID}{display:none!important}",
                cx.evaluateString(scope, "appended[0].textContent", "css", 1, null).toString(),
            )
            assertEquals("1", cx.evaluateString(scope, "stored['${InAppPage.HINT_SEEN_KEY}']", "k", 1, null).toString())
        }
    }

    @Test fun a_document_with_no_root_yet_is_handled_when_the_dom_is_ready() {
        js { cx, scope ->
            cx.evaluateString(scope, InAppPage.JS, "inapp", 1, null)
            assertEquals(0.0, (cx.evaluateString(scope, "appended.length", "n", 1, null) as Number).toDouble(), 0.0)
            cx.evaluateString(scope, "document.head = head; listeners[0]();", "ready", 1, null)
            assertEquals(1.0, (cx.evaluateString(scope, "appended.length", "n", 1, null) as Number).toDouble(), 0.0)
        }
    }

    // The app names two things that live in the trainer's page. If the trainer renames either,
    // the button quietly comes back in the app; this is where that shows up.
    @Test fun the_trainer_page_still_has_the_button_id_and_the_hint_key() {
        val index = File("../../trainer/ui/index.html")
        assumeTrue("trainer source not in this checkout", index.isFile)
        val html = index.readText()
        assertTrue(html.contains("""id="${InAppPage.HIDE_ID}""""))
        assertTrue(html.contains("'${InAppPage.HINT_SEEN_KEY}'"))
    }
}
