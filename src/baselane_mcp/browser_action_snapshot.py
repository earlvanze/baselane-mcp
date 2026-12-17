"""Private primitives for binding a future browser action to its observed state.

This module does not perform browser actions or expose an MCP tool.
"""

# The digest includes DOM markup, field properties, and the complete URL but only
# the digest leaves the page. A changed form therefore invalidates a preview.
# Neither iframe nor shadow DOM contents are represented by this snapshot.
SNAPSHOT_SCRIPT = r'''(async () => {
 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const capture = () => {
   const root = document.documentElement;
   if (!root) return null;
   const markup = root.outerHTML;
   const fields = [...document.querySelectorAll('input, textarea, select')].map(el => ({
     value: el.value, checked: !!el.checked, selectedIndex: el.selectedIndex ?? null,
     selected: el.tagName === 'SELECT' ? [...el.options].map(option => !!option.selected) : null
   }));
   const data = JSON.stringify([location.href, markup, fields]);
   return data.length <= 4000000 ? data : null;
 };
 const before = capture();
 if (before === null) return {error:'snapshot_unavailable'};
 const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(before));
 if (!valid() || capture() !== before) return {error:'page_changed'};
 return {status:'ok', sha256:[...new Uint8Array(hash)].map(x => x.toString(16).padStart(2,'0')).join('')};
})()'''
