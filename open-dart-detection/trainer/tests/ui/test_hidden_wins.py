"""`hidden` must actually hide — swept across EVERY id in the document.

A finished 501 match showed "stats unavailable" with the PREVIOUS
game's recap still painted underneath it. `showSummaryFallback()` does
`$('summary-recap').classList.add('hidden')` and leaves the nodes alone — correct, except
`.summary-recap-layout{display:flex}` sat in a <style> AFTER the generated Tailwind sheet,
tying `.hidden{display:none}` on specificity (both one class) and winning on order. The
element was never hidden.

The trap has two shapes and neither is visible from the TypeScript:
  * a bare `.klass{display:...}` declared after the Tailwind sheet — ties, wins on order;
  * ANY `#id{display:...}` or inline `style="display:..."` — outranks a class outright.

So this test does not read source. It adds `hidden` to every element that has an id and
asserts the computed display is `none`, which is the only claim that actually matters. A new
rule of either shape fails here the moment it is written, instead of in a.
"""


def test_hidden_hides_every_element_with_an_id(ui):
    leaks = ui.evaluate("""() => {
      const rules = [];
      for (const sh of document.styleSheets) {
        let top; try { top = sh.cssRules } catch (e) { continue }
        const walk = (list) => { for (const r of list) {
          // a style rule has a cssRules list too (CSS nesting), usually empty: read it, then recurse
          if (r.style && r.style.display) rules.push(r);
          if (r.cssRules && r.cssRules.length) walk(r.cssRules);
        } };
        walk(top);
      }
      const out = [];
      for (const el of document.querySelectorAll('[id]')) {
        const had = el.classList.contains('hidden');
        el.classList.add('hidden');
        if (getComputedStyle(el).display !== 'none') {
          const why = el.style.display
            ? ['inline style="display:' + el.style.display + '"']
            : rules.filter(r => { try { return el.matches(r.selectorText) } catch (e) { return false } })
                   .map(r => r.selectorText + '{display:' + r.style.display + '}');
          out.push('#' + el.id + ' -> ' + (why.join(' | ') || 'unknown rule'));
        }
        if (!had) el.classList.remove('hidden');
      }
      return out;
    }""")
    assert not leaks, (
        "`hidden` does not hide these — add :not(.hidden) to the offending rule "
        "(or drop the inline display):\n  " + "\n  ".join(leaks))


def test_hidden_hides_every_class_that_sets_display(ui):
    """The sweep above only sees elements with an id that exist at load. A script-built element
    has neither: the Play roster's colour popover (`roster-cpop su-cpop absolute z-10 hidden`,
    no id, made per row) showed as an empty bar under every player until it was
    spotted, because `.su-cpop{display:flex}` ties `.hidden` and comes
    later (the setup screen was shielded by `#setup-pane .hidden`, the Play page was not). So:
    for every plain class selector that sets display, a probe element with that class plus
    `hidden`, outside any pane, must compute to none."""
    leaks = ui.evaluate("""() => {
      const classes = new Set();
      for (const sh of document.styleSheets) {
        let top; try { top = sh.cssRules } catch (e) { continue }
        const walk = (list) => { for (const r of list) {
          if (r.style && r.style.display && r.style.display !== 'none' && r.selectorText) {
            for (const part of r.selectorText.split(',')) {
              const m = part.trim().match(/^\\.([A-Za-z0-9_-]+)$/);
              if (m && m[1] !== 'hidden') classes.add(m[1]);
            }
          }
          if (r.cssRules && r.cssRules.length) walk(r.cssRules);
        } };
        walk(top);
      }
      const out = [];
      for (const c of classes) {
        const probe = document.createElement('div');
        probe.className = c + ' hidden';
        document.body.appendChild(probe);
        if (getComputedStyle(probe).display !== 'none') out.push('.' + c);
        probe.remove();
      }
      return out.length ? out : (classes.size ? [] : ['(no class rules found: the walk is broken)']);
    }""")
    assert not leaks, (
        "`hidden` does not hide an element with these classes — add :not(.hidden) to the "
        "class's display rule:\n  " + "\n  ".join(leaks))
