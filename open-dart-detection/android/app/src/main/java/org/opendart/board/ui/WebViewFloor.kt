package org.opendart.board.ui

object WebViewFloor {
    /**
     * The board pages need a current Android System WebView. The floor is 120,
     * above 83, which the message test uses as "too old".
     */
    const val MIN_MAJOR: Int = 120

    /** Null when the package is unknown or new enough. Never blocks the app. */
    fun check(installedPackage: String?, installedVersion: String?): String? {
        if (installedPackage.isNullOrBlank() || installedVersion.isNullOrBlank()) return null
        val major = installedVersion.substringBefore('.').toIntOrNull() ?: return null
        if (major >= MIN_MAJOR) return null
        return "Android System WebView is $installedVersion; this app was checked with $MIN_MAJOR or newer — " +
            "update it in the Play Store if the board pages misbehave."
    }
}
