// Runs before the page paints. data-js stays for the whole visit: styles.css hides rising content only under it, so with no
// JavaScript nothing is hidden and nothing shows then vanishes when the scripts arrive (AH-83). data-ah="enter" holds the bar's
// and the hero's blocks for their entrance (AH-72, AH-90): motion.js lifts it as it starts the entrance, this timer after 1.4 s
// whatever happens (a deadline for the start: later scripts skip the entrance rather than hide the blocks again). If motion.js
// never ran, load takes data-js off and every item shows. With reduced motion nothing is hidden.
(() => {
  const html = document.documentElement;
  html.setAttribute("data-js", "");
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    html.setAttribute("data-ah", "enter");
    setTimeout(() => html.removeAttribute("data-ah"), 1400);
  }
  addEventListener("load", () => { if (!window.AH) html.removeAttribute("data-js"); });
  // AH-300: the loading screen's clock is CSS (held 600 ms, gone by 1200 ms); here it fades once it is held and loaded
  if (!document.referrer.startsWith(new URL(".", location.href).href) && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const box = document.createElement("div"), crest = new Image(64, 64), word = document.createElement("b");
    let held = false, loaded = false;
    const lift = () => held && loaded && box.setAttribute("data-lift", "");
    box.id = "loading"; box.setAttribute("aria-hidden", "true"); crest.alt = ""; crest.src = "assets/crest4-192.png"; word.textContent = "Loading";
    box.append(crest, ...Array.from({ length: 5 }, () => document.createElement("i")), word);
    box.addEventListener("animationstart", (e) => { if (e.target === box && e.animationName === "hold") for (const a of box.getAnimations()) a.currentTime = Math.max(+a.currentTime || 0, performance.now()); });
    box.addEventListener("animationstart", (e) => { if (e.target === box && e.animationName === "out") { box.setAttribute("data-out", ""); document.dispatchEvent(new Event("ah:lifted")); } });
    box.addEventListener("animationend", (e) => { if (e.target !== box) return; if (e.animationName === "out") box.remove(); else { held = true; lift(); } });
    addEventListener("load", () => { loaded = true; lift(); });
    html.append(box);
  }
  // "Skip to content" focuses the page's content, not only the scroll: a <main> can't take focus, so the next Tab hit the header
  // again. #page is whichever page shows, after a transition too (transition.js); the link stays outside <main>
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a.skip-link"), main = a && document.getElementById("page");
    if (!main) return;
    e.preventDefault();
    main.tabIndex = -1;
    main.focus();
  });
})();
