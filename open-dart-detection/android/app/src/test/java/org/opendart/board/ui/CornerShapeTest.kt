package org.opendart.board.ui

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Native chrome uses one 6 dp corner. The board page is the trainer web UI and is out of this scan.
 * Fully round stays only where a control is a circle; this app has none.
 */
class CornerShapeTest {
    private val circleDrawables = emptySet<String>()

    @Test
    fun `the theme token is 6 dp and buttons take that shape`() {
        val dimens = File(resRoot(), "values/dimens.xml").readText()
        val themes = File(resRoot(), "values/themes.xml").readText()
        assertTrue(dimens.contains("<dimen name=\"corner_radius\">6dp</dimen>"))
        assertTrue(themes.contains("cornerSize\">@dimen/corner_radius"))
        for (slot in listOf(
            "shapeAppearanceCornerExtraSmall",
            "shapeAppearanceCornerSmall",
            "shapeAppearanceCornerMedium",
            "shapeAppearanceCornerLarge",
            "shapeAppearanceCornerExtraLarge",
        )) {
            assertTrue("$slot is not the 6 dp token", themes.contains("$slot\">@style/ShapeAppearance.OCDBoard"))
        }
        assertTrue(themes.contains("materialButtonStyle\">@style/Widget.OCDBoard.Button"))
        assertTrue(themes.contains("borderlessButtonStyle\">@style/Widget.OCDBoard.Button.TextButton"))
    }

    @Test
    fun `xml corners use the 6 dp token and ovals stay on the named circle list`() {
        val badRadius = mutableListOf<String>()
        val ovals = mutableListOf<String>()
        for (file in xmlFiles()) {
            val rel = file.relativeTo(resRoot()).path
            if (rel.startsWith("mipmap") || rel.contains("ic_launcher")) continue
            val text = file.readText()
            for (m in Regex("""android:radius="([^"]+)"""").findAll(text)) {
                val value = m.groupValues[1]
                if (value != "@dimen/corner_radius" && value != "6dp") badRadius += "$rel: $value"
            }
            if (text.contains("android:shape=\"oval\"") || text.contains("android:shape=\"ring\"")) ovals += rel
        }
        assertTrue("corner radius other than 6 dp: $badRadius", badRadius.isEmpty())
        assertEquals(circleDrawables, ovals.toSet())
    }

    @Test
    fun `kotlin native ui does not invent another corner or circle`() {
        val bad = mutableListOf<String>()
        val main = File(appRoot(), "src/main/java")
        for (file in main.walkTopDown().filter { it.isFile && it.extension == "kt" }) {
            val text = file.readText()
            val rel = file.relativeTo(main).path
            if (text.contains("RoundedCornerShape") || text.contains("CircleShape") || text.contains("GradientDrawable")) {
                bad += rel
            }
            if (Regex("""cornerRadius|CornerRadius""").containsMatchIn(text)) bad += rel
        }
        assertTrue("ad-hoc shape in native code: $bad", bad.isEmpty())
    }

    private fun appRoot(): File {
        var dir: File? = File("").absoluteFile
        while (dir != null) {
            if (File(dir, "src/main/res/values/themes.xml").isFile) return dir
            if (File(dir, "app/src/main/res/values/themes.xml").isFile) return File(dir, "app")
            dir = dir.parentFile
        }
        error("app dir not found")
    }

    private fun resRoot(): File = File(appRoot(), "src/main/res")

    private fun xmlFiles(): List<File> = resRoot().walkTopDown().filter { it.isFile && it.extension == "xml" }.toList()
}
