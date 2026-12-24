"""The help page's checkout table says what the board suggests.

`trainer/ui/src/panes/help.ts` carries a hand-written table of routes per checkout style. A
change to the finish rules that forgets it leaves the help page telling a player one route while
the shaded slots show another. Every single-score row is compared with `checkout_route(R, 3)`;
range rows ("41–49") and prose cells other than "same as D20" are not checked.
"""
import re
from pathlib import Path

from trainer.games.finish import checkout_route

HELP = Path(__file__).resolve().parents[1] / "ui" / "src" / "panes" / "help.ts"
_ROW = re.compile(r"<tr><td>(?:<b>)?(\d+)(?:</b>)?</td>((?:<td>.*?</td>){3})</tr>")
_CELL = re.compile(r"<td>(.*?)</td>")


def _rows():
    text = HELP.read_text(encoding="utf-8")
    block = text[text.index("checkout_style:"):]
    block = block[:block.index("</table>")]
    for m in _ROW.finditer(block):
        cells = [re.sub(r"</?b>", "", c).strip() for c in _CELL.findall(m.group(2))]
        yield int(m.group(1)), cells


def test_help_checkout_table_matches_the_rules():
    rows = list(_rows())
    assert len(rows) >= 15
    wrong = []
    for rem, cells in rows:
        d20 = cells[0]
        for style, cell in zip(("d20", "d16", "aggressive"), cells):
            if cell.startswith("same as D20"):
                cell = d20
            if not re.fullmatch(r"[A-Z0-9·]+", cell):
                continue
            want = "·".join(checkout_route(rem, 3, style=style) or [])
            if cell != want:
                wrong.append((rem, style, cell, want))
    assert not wrong, wrong
