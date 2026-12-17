"""Shared open-shadow-root traversal for indexed browser controls."""

_HELPERS = r'''
 // Keep the order identical in all indexed control tools: document first,
 // then each discovered open shadow root in discovery order.
 const shadowRoots = () => {
   const roots = [document];
   for (let i = 0; i < roots.length; i++)
     for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
   return roots;
 };
 const shadowQuery = selector => shadowRoots().flatMap(root => [...root.querySelectorAll(selector)]);
 const hiddenInTree = el => {
   let node = el, assigned = false;
   while (node) {
     if (node.closest?.('[hidden], [inert], [aria-hidden="true"]')) return true;
     if (node.tagName === 'SLOT' && !assigned && node.assignedNodes().length) return true;
     if (node.parentElement?.shadowRoot && !node.assignedSlot) return true;
     const style = getComputedStyle(node);
     if (style.display === 'none' || (style.opacity === '0' && !(node === el &&
       el.tagName === 'INPUT' && ['checkbox','radio'].includes((el.type || '').toLowerCase())))) return true;
     if (node.tagName === 'SLOT' && style.visibility !== 'visible') return true;
     assigned = !!node.assignedSlot;
     node = node.assignedSlot || node.parentElement || node.getRootNode?.()?.host || null;
   }
   return false;
 };
'''


def extend(script, snapshot=False):
    """Expand a document-only control script without changing its public protocol."""
    marker = ' const referencedLabel ='
    if script.count(marker) != 1:
        raise ValueError('incompatible browser control script')
    script = script.replace(marker, _HELPERS + marker, 1)
    script = script.replace("document.getElementById(id)?.textContent", "(el.getRootNode?.()?.getElementById?.(id) || document.getElementById?.(id))?.textContent")
    selector = "document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable=\"false\"]), tbody tr, [role=\"row\"], [role=\"button\"], [role=\"link\"], [role=\"checkbox\"], [role=\"radio\"], [role=\"switch\"], [role=\"option\"], [role=\"menuitem\"], [role=\"menuitemcheckbox\"], [role=\"menuitemradio\"], [role=\"tab\"], [role=\"combobox\"], [role=\"dialog\"] div[tabindex=\"-1\"]')"
    if script.count(selector) != 1:
        raise ValueError('incompatible browser control selector')
    script = script.replace(selector, selector.replace('document.querySelectorAll', 'shadowQuery'))
    script = script.replace("!el.closest('[hidden], [inert], [aria-hidden=\"true\"]')", '!hiddenInTree(el)')
    # The original opacity helper stops at a shadow boundary; hiddenInTree
    # checks the complete composed ancestry, including slotted elements.
    script = script.replace(' && opaque(el)', '')
    if snapshot:
        script = script.replace("[...document.querySelectorAll('input, textarea, select')]", "shadowQuery('input, textarea, select')")
        script = script.replace('document.documentElement.outerHTML, fields]', 'document.documentElement.outerHTML, shadowRoots().slice(1).map(root => root.innerHTML), fields]')
    return script
