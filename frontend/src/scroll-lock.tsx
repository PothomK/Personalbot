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
