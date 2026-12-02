// react-remove-scroll's event and focus handling stays enabled. Personalbot's
// viewport shell never scrolls, so a static body rule covers the scrollbar
// part without the upstream runtime-injected stylesheet blocked by our CSP.
import { useEffect } from "react";
export const zeroRightClassName = "right-scroll-bar-position";
export const fullWidthClassName = "width-before-scroll-bar";
let activeLocks = 0;
export function RemoveScrollBar() {
  useEffect(() => {
    document.body.setAttribute("data-scroll-locked", String(++activeLocks));
    return () => {
      if (--activeLocks) document.body.setAttribute("data-scroll-locked", String(activeLocks));
      else document.body.removeAttribute("data-scroll-locked");
    };
  }, []);
  return null;
}
