// Page transitions (AH-73, John 2026-10-30): the three pages feel like one canvas. A click on a link to another of them
// fetches that page (already fetched on hover, focus or touch), and only its <main id="page"> is swapped: the notice
// bar, the header, the field behind (field.js) and the footer stay mounted, and get the new page's links and current
// state. The two pages share the screen side by side, split by one moving vertical edge drawn as a 2px gold line: the
// new page is uncovered from the right as the old one is covered from the left, each clipped to its side of the edge,
// so text is never drawn over text. The old page drifts left and dims a little, the new one settles from the right, all
// by the clock (WAAPI, 800 ms, on the site's --ease-out); the new page's own entrance starts as the edge passes halfway,
// through motion.js ("ah:page"). The clip-path that keeps the two pages apart is the one property here that is not a
// transform or an opacity: no other can split the screen along a moving edge (docs/design/motion.md). The document
// never unloads, so there is no white frame between pages. Back and Forward run the same transition the other way and
// return to the scroll position kept in history.state. Anything that is not a plain click on one of the three pages (a
// modifier key, a new tab, a download, another site, a #hash on this page) is left to the browser; a page that does
// not come back whole is opened the ordinary way, and a link to the page already shown takes the reader to its top
// (AH-132). With reduced motion the page is swapped in one step. Page scripts
// set themselves up on "ah:page" and let go on "ah:leave" (home.js, support.js).
(() => {
  const html = document.documentElement;
  const PAGES = ["index.html", "privacy.html", "support.html", "terms.html", "thanks.html", "checks.html", "how.html", "cases.html", "code-signing.html", "testers.html"];
  // A crossfade drew both headlines half-opaque in one place at 300 ms, a smudge that read as a glitch (AH-73 review,
  // 1440 x 900 screenshots, 2026-10-30). A curtain keeps both pages moving at once with never a pixel of one over the
  // other: one edge, and the drift and dim on the same curve so the clips stay true to the edge in every frame. The
  // curve is the site's own --ease-out (AH-83): a fast start and a long landing, like every other motion here. The new
  // page's entrance starts when the edge is halfway across (81 ms on that curve), read from the curve itself: started
  // later than the edge, the right of the screen showed an empty page (AH-73, 450 ms)
  const EASE = getComputedStyle(html).getPropertyValue("--ease-out").trim() || "cubic-bezier(.16, 1, .3, 1)";
  const DUR = 800, DRIFT = 0.06, DIM = 0.6, HALF = window.AH && window.AH.ease ? Math.round(DUR * window.AH.ease.when(0.5)) : 80;
  const dir = location.pathname.slice(0, location.pathname.lastIndexOf("/") + 1);
  const pageOf = (u) => {
    if (u.origin !== location.origin) return null;
    const d = u.pathname.slice(0, u.pathname.lastIndexOf("/") + 1), f = u.pathname.slice(d.length) || "index.html";
    return d === dir && PAGES.includes(f) ? f : null;
  };
  let current = pageOf(location), index = 0, seq = 0, run = null;
  if (!current || !document.getElementById("page") || !window.fetch || !window.DOMParser) return;

  // Where each history entry was scrolled to lives in its state; the browser's own restoration would move the old
  // page before it leaves. A reload (or a return from another site) still comes back to its place.
  const st = history.state;
  if (st && st.ah === 1 && Number.isInteger(st.i)) {
    index = st.i;
    const nav = performance.getEntriesByType("navigation")[0];
    if (nav && nav.type !== "navigate" && typeof st.y === "number" && !location.hash) addEventListener("load", () => scrollTo(0, st.y), { once: true });
  } else history.replaceState({ ah: 1, i: 0, y: Math.round(scrollY) }, "");
  history.scrollRestoration = "manual";
  addEventListener("pagehide", () => { history.scrollRestoration = "auto"; });
  addEventListener("pageshow", (e) => { if (e.persisted) history.scrollRestoration = "manual"; });
  const save = () => history.replaceState({ ah: 1, i: index, y: Math.round(scrollY) }, "");
  // AH-170 F2: kept as the reader scrolls too, a moment after the page comes to rest: kept only at a link's click, the
  // place a reader scrolled to before Back was never written, and Forward came back to the page's top. Never after a
  // Back or Forward has begun (the entry is the next page's by then)
  let resting = 0;
  addEventListener("scroll", () => { clearTimeout(resting); resting = setTimeout(save, 150); }, { passive: true });

  // each page fetched once a visit; a failed fetch is forgotten so the click after it can try again
  const cache = new Map();
  function load(u) {
    const key = u.href.split("#")[0];
    if (!cache.has(key)) {
      const got = fetch(key, { credentials: "same-origin" })
        .then((r) => (r.ok && /^text\/html/.test(r.headers.get("content-type") || "") ? r.text() : Promise.reject(r.status)))
        .then((text) => new DOMParser().parseFromString(text, "text/html"));
      got.catch(() => cache.delete(key));
      cache.set(key, got);
    }
    return cache.get(key).catch(() => null);
  }

  const linkOf = (el) => (el && el.closest ? el.closest("a[href]") : null);
  function target(a) {
    if (!a || a.hasAttribute("download") || (a.target && a.target !== "_self")) return null;
    const u = new URL(a.getAttribute("href"), location.href), p = pageOf(u);
    return p && p !== current ? u : null; // this page's own #hash links and reloads behave as always
  }
  // a link to the page already shown, with no #hash ("Privacy & security" on privacy.html): the browser reloaded the
  // document for it, a white frame, the entrance again and the scroll and the page's state gone, about four times in ten
  // quick clicks (AH-132). It goes back to the page's top instead
  function here(a) {
    if (a.hasAttribute("download") || (a.target && a.target !== "_self")) return false;
    const u = new URL(a.getAttribute("href"), location.href);
    return !u.hash && u.search === location.search && pageOf(u) === current;
  }
  const warm = (e) => { const u = target(linkOf(e.target)); if (u) load(u); };
  document.addEventListener("pointerover", warm, { passive: true });
  document.addEventListener("focusin", warm);
  document.addEventListener("touchstart", warm, { passive: true });

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = linkOf(e.target);
    if (!a) return;
    save(); // the place to come back to, for a #hash link on this page too
    if (here(a)) {
      e.preventDefault();
      scrollTo({ top: 0, behavior: (window.AH ? window.AH.still : matchMedia("(prefers-reduced-motion: reduce)").matches) ? "auto" : "smooth" });
      return;
    }
    const u = target(a);
    if (!u) return;
    e.preventDefault();
    go(u, true, null, false);
  });

  // a page a script sends the reader to (the contact form's thank-you page, AH-133) changes the way a click on a link
  // does; one this script cannot bring in is left to the sender, which then loads it the ordinary way
  document.addEventListener("ah:go", (e) => {
    const u = new URL(e.detail, location.href);
    if (!pageOf(u) || pageOf(u) === current) return;
    e.preventDefault();
    save();
    go(u, true, null, false);
  });

  addEventListener("popstate", (e) => {
    clearTimeout(resting);
    const s = e.state, u = new URL(location.href), p = pageOf(u);
    if (!p) return;
    const y = s && typeof s.y === "number" ? s.y : null;
    if (p === current) { // a #hash entry on this page: restoration is manual, so put the scroll back here
      seq++;
      document.dispatchEvent(new CustomEvent("ah:going", { detail: u })); // a change begun a moment ago is dropped: the mark goes back
      if (y !== null) scrollTo(0, y); else { const el = find(document, u.hash); if (el) el.scrollIntoView(); }
      return;
    }
    const back = s && Number.isInteger(s.i) ? s.i < index : true;
    if (s && Number.isInteger(s.i)) index = s.i;
    go(u, false, y, back);
  });

  async function go(u, push, y, back) {
    const n = ++seq;
    document.dispatchEvent(new CustomEvent("ah:going", { detail: u })); // the header's wine mark starts for it at the press (AH-283)
    const doc = await load(u);
    if (n !== seq) return; // a later click or Back won
    const src = doc && doc.getElementById("page");
    if (!src) { if (push) location.assign(u.href); else location.reload(); return; }
    if (push) { save(); history.pushState({ ah: 1, i: ++index, y: 0 }, "", u.href); }
    swap(doc, src, u, y, back);
  }

  function find(root, hash) {
    let id = "";
    try { id = decodeURIComponent((hash || "").slice(1)); } catch { return null; }
    return id ? [...root.querySelectorAll("[id]")].find((el) => el.id === id) || null : null;
  }

  // The header, notice bar and footer stay the same elements: only what differs (a link's target, aria-current, a
  // footer link's words) is changed in place, so nothing in them moves or flickers. What motion.js wrote on them (the
  // footer's reveal, AH-93) is kept: dropped, the footer went see-through on every page change
  const KEEP = new Set(["data-revealed", "data-settled", "data-marked", "data-closing", "inert", "style"]);
  // the header's nav carries the wine mark (the block at the end, AH-283): a node the fetched page has no twin for
  const kids = (n) => [...n.childNodes].filter((k) => k.className !== "nav-mark");
  function morph(a, b) {
    if (a.isEqualNode(b)) return;
    const ak = kids(a), bk = kids(b);
    if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName || ak.length !== bk.length) { a.replaceWith(document.importNode(b, true)); return; }
    if (a.nodeType !== 1) { a.nodeValue = b.nodeValue; return; }
    for (const { name } of [...a.attributes]) if (!b.hasAttribute(name) && !KEEP.has(name)) a.removeAttribute(name);
    for (const { name, value } of [...b.attributes]) if (a.getAttribute(name) !== value) a.setAttribute(name, value);
    ak.forEach((k, i) => morph(k, bk[i]));
  }

  function swap(doc, src, u, y, back) {
    if (run) run.end();
    const old = document.getElementById("page"), next = document.importNode(src, true);
    // the old page's moving parts keep the pose they have now while it leaves: an entrance (WAAPI, which motion.js
    // cancels below), a reveal mid-rise (a CSS transition) and the scroll-linked decoration (a scroll timeline would
    // replay on a pinned page). Read before anything moves, written inline over all three
    const frozen = [...old.querySelectorAll("[data-enter], .reveal-item, .rule, [data-depth]")].map((el) => { const c = getComputedStyle(el); return [el, c.transform, c.translate, c.opacity]; });
    for (const [el, tf, tr, op] of frozen) { const s = el.style; s.transition = s.animation = "none"; s.transform = tf; s.translate = tr; s.opacity = op; }
    const r = old.getBoundingClientRect(), notice = document.querySelector(".notice-bar");
    // while the pages trade places the browser must not "anchor" the scroll to a node of the leaving page (it moved
    // the new page to 738 px instead of its top); also lifts the field over the moving pages (styles.css)
    html.setAttribute("data-moving", "");

    document.title = doc.title;
    // the head tags that say which page this is (AH-119): a link copied from the address bar after a page change shares
    // the new page's canonical address and card, never the first page's
    for (const [sel, at] of [['meta[name="description"]', "content"], ['link[rel="canonical"]', "href"], ['meta[property="og:title"]', "content"],
      ['meta[property="og:description"]', "content"], ['meta[property="og:url"]', "content"]]) {
      const theirs = doc.querySelector(sel), mine = document.querySelector(sel);
      if (theirs && mine) mine.setAttribute(at, theirs.getAttribute(at));
      else if (theirs) document.head.append(document.importNode(theirs, true));
      else if (mine) mine.remove();
    }
    if (doc.body.id) document.body.id = doc.body.id; else document.body.removeAttribute("id");
    for (const sel of [".notice-bar", "header.bar", "footer.foot"]) {
      const a = document.querySelector(sel), b = doc.querySelector(sel);
      if (a && b) morph(a, b);
    }

    // the old page lets go of its timers, then is pinned where it is on screen, out of the flow, for its exit
    document.dispatchEvent(new CustomEvent("ah:leave", { detail: { root: old } }));
    old.removeAttribute("id");
    old.setAttribute("aria-hidden", "true");
    old.inert = true;
    const s = old.style;
    s.position = "fixed"; s.top = r.top + "px"; s.left = r.left + "px"; s.width = r.width + "px"; s.margin = "0"; s.pointerEvents = "none";
    old.after(next); // the new page is in the document before the old one leaves it: no frame without a page
    current = pageOf(u);

    // where the new page opens: its saved place (Back, Forward), its #anchor, or its top with the header where it was. A
    // second blind review (AH-138) asked for the very top, the notice line shown, but the header, which stays mounted
    // over the curtain, then dropped 36 px at the swap; the first review praised that it stays put, so it does
    const anchor = y === null ? find(next, u.hash) || find(document, u.hash) : null;
    if (y !== null) scrollTo(0, y);
    else if (anchor) anchor.scrollIntoView();
    else scrollTo(0, Math.min(scrollY, notice ? notice.offsetTop + notice.offsetHeight : 0)); // a sticky bar's offsetTop is where it is stuck
    history.replaceState({ ah: 1, i: index, y: Math.round(scrollY) }, "");

    const still = window.AH ? window.AH.still : matchMedia("(prefers-reduced-motion: reduce)").matches;
    // motion.js starts on the new page (the old one keeps the poses frozen above); its entrance and reveals wait,
    // hidden, until the edge is halfway across
    document.dispatchEvent(new CustomEvent("ah:page", { detail: { root: next, wait: still ? 0 : HALF } }));

    const h = next.querySelector("h1");
    if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); }

    if (still) { old.remove(); html.removeAttribute("data-moving"); return; }
    // Forward, the edge runs from the right side to the left; Back, from the left to the right. With e the eased progress
    // and W the width, the edge is at W(1 - e) (Forward), the old page moves by -DRIFT W e and the new one by
    // DRIFT W (1 - e); each clip, in its page's own frame, is then (1 - DRIFT) W e or (1 - DRIFT) W (1 - e): linear in e,
    // so keyframes on one curve keep both clips on the edge at every frame
    const W = r.width, far = (1 - DRIFT) * W, d = DRIFT * W, k = back ? -1 : 1;
    const side = (l, rt) => `inset(0px ${rt}px 0px ${l}px)`;
    const seam = document.createElement("div");
    seam.id = "seam";
    seam.setAttribute("aria-hidden", "true");
    document.body.append(seam);
    const timing = { duration: DUR, easing: EASE };
    const anims = [
      old.animate([{ transform: "translate3d(0px, 0, 0)", clipPath: side(0, 0), opacity: 1 },
        { transform: `translate3d(${-d * k}px, 0, 0)`, clipPath: back ? side(far, 0) : side(0, far), opacity: DIM }], { ...timing, fill: "forwards" }),
      next.animate([{ transform: `translate3d(${d * k}px, 0, 0)`, clipPath: back ? side(0, far) : side(far, 0) },
        { transform: "translate3d(0px, 0, 0)", clipPath: side(0, 0) }], { ...timing, fill: "backwards" }),
      seam.animate([{ transform: `translate3d(${back ? -1 : W - 1}px, 0, 0)` }, { transform: `translate3d(${back ? W - 1 : -1}px, 0, 0)` }], { ...timing, fill: "both" }),
    ];
    const me = {
      end() { // also when frames stall (a background tab) or another click comes first
        if (run !== me) return;
        run = null; clearTimeout(me.timer);
        for (const a of anims) a.cancel();
        old.remove(); seam.remove();
        html.removeAttribute("data-moving");
      },
    };
    run = me;
    // the old page leaves when all three animations have finished; the timer only if they never do (frames stalled, a
    // background tab). 300 ms past the end: a loaded box started the motion 170 ms late and drew a frame every 80 ms,
    // so the animations finished at 1050 to 1150 ms, against tools/test_site.mjs's 1160 ms, and a timer at that very
    // mark lost to its own jitter. By then --ease-out has moved the edge more than 99.5% of the way
    me.timer = setTimeout(me.end, DUR + 300);
    Promise.all(anims.map((a) => a.finished)).then(me.end, () => {});
  }
})();

// The phone's menu (AH-126): the Menu button opens and closes the header's links (styles.css shows the button, and hides
// the closed links, only on a phone with this script running). Escape closes it and gives focus back to the button; a
// link closes it as it is followed. Listeners on the document, so the header kept across page changes needs no new
// ones, and its own block, apart from the transitions above, so either can change alone.
// It grows out of the bar (AH-283, John 2026-12-03) by CSS transitions on the state (styles.css), so a press mid-way goes on
// from the pose it has (AH-148). Here: the button says Close or Menu, and a closing menu stays drawn and inert (data-closing)
// until its exit has finished
(() => {
  const html = document.documentElement;
  const still = () => (window.AH ? window.AH.still : matchMedia("(prefers-reduced-motion: reduce)").matches);
  const btn = () => document.querySelector(".menu-btn");
  let closing = null; // { nav, done }
  const drop = () => { if (closing) closing.done(); };
  // open, it closes as a popover does (AH-138 review): on a press anywhere outside it and its button, and once the page
  // has scrolled more than 8 px from where it opened
  let from = 0;
  const outside = (e) => { const b = btn(); if (b && !(e.target.closest && e.target.closest(".menu-btn, #main-nav"))) set(b, false); };
  const scrolled = () => { const b = btn(); if (b && Math.abs(scrollY - from) > 8) set(b, false); };
  const watch = (on) => { const f = on ? addEventListener : removeEventListener;
    f("pointerdown", outside, { capture: true, passive: true }); f("scroll", scrolled, { passive: true }); };
  function set(b, open) {
    const nav = document.getElementById(b.getAttribute("aria-controls"));
    if (open === (b.getAttribute("aria-expanded") === "true")) return;
    const drawn = !!nav && nav.getClientRects().length > 0; // read before the state changes: a closed menu has no box
    // its links must be at rest as it opens: opened during the first load's entrance, they were still flying in from past the screen's
    // right edge (motion.js) and, drawn at once, showed over the page before the paper; the closed menu is shown for a moment, with no
    // frame between, so those animations can be found and dropped before the state changes and its own transitions start from closed
    if (open && !drawn && nav) { nav.style.display = "grid"; for (const a of nav.getAnimations({ subtree: true })) a.cancel(); void nav.offsetWidth; nav.style.display = ""; }
    if (open && nav) nav.style.setProperty("--under", b.closest(".bar").getBoundingClientRect().bottom + "px"); // exactly the room under the bar: a capped menu ends at the screen's edge
    b.setAttribute("aria-expanded", String(open));
    b.textContent = open ? "Close" : "Menu";
    if (open) {
      drop();
      from = scrollY; watch(true);
      return;
    }
    watch(false);
    if (!drawn || still()) return;
    nav.setAttribute("data-closing", "");
    nav.inert = true;
    const me = { done() {
      if (closing !== me) return;
      closing = null; clearTimeout(me.timer);
      nav.removeAttribute("data-closing"); nav.inert = false;
    } };
    closing = me;
    Promise.all(nav.getAnimations({ subtree: true }).filter((a) => a.transitionProperty).map((a) => a.finished)).then(me.done, () => {});
    me.timer = setTimeout(me.done, (parseFloat(getComputedStyle(html).getPropertyValue("--pop-out")) || 160) + 150); // if the transitions never end (a hidden tab)
  }
  document.addEventListener("click", (e) => {
    const b = btn(), t = e.target.closest ? e.target : null;
    if (!b || !t) return;
    if (t.closest(".menu-btn")) set(b, b.getAttribute("aria-expanded") !== "true");
    else if (t.closest("#main-nav a")) set(b, false);
  });
  document.addEventListener("keydown", (e) => {
    const b = btn();
    if (e.key !== "Escape" || !b || b.getAttribute("aria-expanded") !== "true") return;
    set(b, false);
    b.focus();
  });
})();

// The mark (AH-283, John 2026-12-03): on a laptop one <span class="nav-mark" aria-hidden="true"> in the nav lies where the current
// link's own border was (posed like home.js's tab mark) and follows aria-current, which morph moves at a page change: it slides
// with the tab mark's tokens, draws in from the left edge or fades out where a page has no current link, and jumps under reduced
// motion. It starts at the press (ah:going, from the destination's URL), not when the page lands. It takes over only once placed
// (data-marked), after the fonts and the first entrance, so no line shows twice
(() => {
  const nav = document.getElementById("main-nav");
  if (!nav || !nav.animate || !window.AH) return;
  const css = getComputedStyle(document.documentElement), num = (n, d) => parseFloat(css.getPropertyValue(n)) || d;
  const SLIDE = num("--slide-dur", 300), STRETCH = num("--stretch", 1.12), OUT = num("--pop-out", 160), EASE = css.getPropertyValue("--ease-out").trim() || "ease-out";
  const mark = nav.appendChild(document.createElement("span"));
  mark.className = "nav-mark";
  mark.setAttribute("aria-hidden", "true");
  let at = null, slide = null, ready = false;
  const poseOf = (a) => ({ x: a.offsetLeft, y: a.offsetTop + a.offsetHeight - 2, w: a.offsetWidth });
  const posed = (q) => `translate(${q.x}px, ${q.y}px) scaleX(${q.w})`;
  const same = (p, q) => (p ? !!q && Math.abs(p.x - q.x) < 0.5 && Math.abs(p.y - q.y) < 0.5 && Math.abs(p.w - q.w) < 0.5 : !q);
  function put(move, a = nav.querySelector('a[aria-current="page"]')) {
    const to = a && poseOf(a);
    if (move && same(at, to)) return; // already on its way there (or there): the swap lands on what the press began
    let from = at;
    if (slide) { const c = getComputedStyle(mark), m = new DOMMatrix(c.transform); from = +c.opacity > 0 ? { x: m.e, y: m.f, w: m.a } : null; slide.cancel(); slide = null; }
    at = to;
    mark.style.opacity = to ? "" : "0";
    if (to) mark.style.transform = posed(to);
    if (!move || window.AH.still || (!from && !to)) return;
    let keys, easing = window.AH.INOUT, duration = SLIDE;
    if (!to) { keys = [{ opacity: 1 }, { opacity: 0 }]; easing = EASE; duration = OUT; }
    else if (!from) keys = [{ transform: posed({ ...to, w: 0 }) }, { transform: posed(to) }];
    else { const w = ((from.w + to.w) / 2) * STRETCH, c = (from.x + from.w / 2 + to.x + to.w / 2) / 2;
      keys = [{ transform: posed(from) }, { transform: posed({ x: c - w / 2, y: from.y, w }), offset: 0.5 }, { transform: posed(to) }]; }
    const s = slide = mark.animate(keys, { duration, easing });
    s.finished.then(() => { if (slide === s) slide = null; }, () => {});
  }
  const show = () => { ready = true; put(false); nav.setAttribute("data-marked", ""); };
  (document.fonts ? document.fonts.ready : Promise.resolve())
    .then(() => Promise.all(nav.getAnimations({ subtree: true }).map((x) => x.finished)))
    .then(show, show);
  const file = (u) => u.pathname.slice(u.pathname.lastIndexOf("/") + 1) || "index.html";
  document.addEventListener("ah:going", (e) => { if (ready) put(true, [...nav.querySelectorAll("a")].find((a) => !a.hash && file(a) === file(e.detail)) || null); });
  new MutationObserver(() => { if (ready) put(true); }).observe(nav, { attributes: true, attributeFilter: ["aria-current"], subtree: true });
  if (window.ResizeObserver) { const ro = new ResizeObserver(() => { if (ready) put(false); }); ro.observe(nav); for (const a of nav.querySelectorAll("a")) ro.observe(a); }
})();
