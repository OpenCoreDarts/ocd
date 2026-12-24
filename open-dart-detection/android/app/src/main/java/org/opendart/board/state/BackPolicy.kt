package org.opendart.board.state

enum class BackAction { WEB_BACK, OPEN_SHEET, CLOSE_SHEET }

/** Back never leaves the app. The sheet closes first; otherwise the page; otherwise the sheet opens. */
fun back(sheetOpen: Boolean, canGoBack: Boolean): BackAction = when {
    sheetOpen -> BackAction.CLOSE_SHEET
    canGoBack -> BackAction.WEB_BACK
    else -> BackAction.OPEN_SHEET
}
