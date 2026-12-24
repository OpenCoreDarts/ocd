package org.opendart.board.state

import org.junit.Assert.assertEquals
import org.junit.Test

class BackPolicyTest {
    @Test fun back_closes_the_sheet_then_goes_back_in_the_page_then_opens_the_sheet_and_never_exits() {
        assertEquals(BackAction.CLOSE_SHEET, back(sheetOpen = true, canGoBack = true))
        assertEquals(BackAction.WEB_BACK, back(false, true))
        assertEquals(BackAction.OPEN_SHEET, back(false, false))
    }
}
