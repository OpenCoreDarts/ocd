package org.opendart.board.ui

import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import com.google.android.material.bottomsheet.BottomSheetDialog
import org.opendart.board.R

/** Trainer, Board mode, Rescan, About, Exit. (The Pi's voice page left with the two-apps split.) */
class Sheet(activity: MainActivity, items: List<Pair<String, () -> Unit>>) {
    val dialog: BottomSheetDialog = BottomSheetDialog(activity)

    init {
        val root = activity.layoutInflater.inflate(R.layout.sheet, null) as LinearLayout
        val list = root.findViewById<LinearLayout>(R.id.sheet_items)
        for ((label, action) in items) {
            val button = Button(activity)
            button.text = label
            button.setOnClickListener {
                dialog.dismiss()
                action()
            }
            list.addView(
                button,
                ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
        }
        dialog.setContentView(root)
    }

    fun show() {
        dialog.show()
    }
}
