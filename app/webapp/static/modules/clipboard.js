// Copy-to-clipboard with a textarea + execCommand fallback: the
// Clipboard API needs a secure context, which the documented plain-HTTP LAN
// access (`http://<local-ip>:8502`, docs/running/running-and-access.md) never has, so
// `navigator.clipboard` is undefined there and a bare `writeText` throws with
// nothing on screen. Shared by every caller instead of re-typing the fallback.
//
// `host` is where the fallback's textarea goes. A caller inside an open modal
// sheet passes the sheet: the page behind a modal is inert, so a textarea out
// there takes no focus and the copy takes nothing.
export async function copyText(text, host = document.body) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "visually-hidden";
    const previous = document.activeElement;
    host.appendChild(area);
    area.focus({ preventScroll: true });
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (_) {
      copied = false;
    }
    area.remove();
    previous?.focus?.({ preventScroll: true });
    return copied;
  }
}
