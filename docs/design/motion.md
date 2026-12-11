# Motion on the website (AH-83, AH-84, AH-85, AH-89 to AH-93, AH-138, AH-148, AH-183, AH-283, AH-300)

How the site moves, and how to change it. The real code is in `site/styles.css` (tokens and states), `site/boot.js`
(the first mark), `site/motion.js` (entrance, reveal, glide, the wheel's catch-up, scroll fallback), `site/home.js` (the
sample sheet's skeleton, detail box, tab mark, the download's skeleton and the Copy button), `site/field.js`
(the background) and `site/transition.js` (page changes, the phone's menu and the laptop's wine mark). `tools/test_site.mjs --browser` checks every promise below.

## Rules

1. Only `transform`, `translate` and `opacity` are animated. The GPU composites them without a layout or a paint.
   The static half of `tools/test_site.mjs` fails on any other property in a `transition` or `@keyframes` (the Copy
   button's icon blur is the one exception, below).
2. Two curves. `--ease-out: cubic-bezier(.16, 1, .3, 1)`, a fast start and a long, soft landing, drives everything that
   arrives: the bar's and the hero's entrance, the reveal, the card lift, the hairlines, the filters'
   fill, the raised cell, the page curtain, the browser's own page crossfade and the field's fade-in.
   `--ease-in-out: cubic-bezier(.65, 0, .35, 1)`, soft at both ends, drives what starts from rest and must not jerk:
   the glide, the skeleton's band of light and the tab mark's slide. Linear is used once, on purpose: the
   depth drift of labels and headlines, because a parallax has to move in step with the scroll bar. No curve overshoots:
   every `cubic-bezier` keeps both control points' y within [0, 1] (no spring, no bounce; a static test holds it).
3. Content moves once, by the clock, when it is seen (an IntersectionObserver, never a scroll listener). Decoration
   moves with the scroll bar, as a pure function of the scroll position: stop and it stops, scroll back and it
   reverses.
4. Nothing is ever hidden without JavaScript, and nothing shows and then vanishes when the scripts arrive.
5. With `prefers-reduced-motion: reduce` nothing moves and nothing is hidden (`document.getAnimations()` is empty).

## The tokens (one source of truth)

```css
:root {
  --ease-out: cubic-bezier(.16, 1, .3, 1);
  --ease-in-out: cubic-bezier(.65, 0, .35, 1); /* the glide, the skeleton's light */
  --enter-dur: 1400ms; --enter-step: 160ms; --enter-shift: 120px; /* the hero's entrance */
  --enter-bar-step: 75ms; --enter-lead: 120ms; /* the bar's blocks start 75 ms apart, the hero 120 ms after them (350 ms
     put a slow phone's headline past its 2.5 s budget) */
  --reveal-dur: 1100ms; /* how long an item takes to rise into place */
  --reveal-rise: 24px;  /* the slide distance: how far below its place an item waits (20 to 30 px reads best) */
  --stagger: 90ms;      /* the stagger speed: the gap between items of one group that rise together */
  --stagger-cap: 6;     /* after this many steps, later items start together, so a long list never drags */
  --lift-dur: 1200ms; --ease-lift: cubic-bezier(.33, 1, .68, 1); /* the checks' heading turned face up */
  --skeleton-dur: 1300ms; --land-step: 30ms; --land-fade: 280ms; /* the sample sheet loading (rows land 30 ms apart) */
  --fill-dur: 350ms; --podium-dur: 250ms; /* filter and button fill, raised cell */
  /* AH-138 */
  --stagger-row: 30ms;   /* list rows: a table's rows, a list's items, a ledger's cells (data-reveal-group="rows") */
  --press: .97; --press-dur: 120ms;       /* a press settles to 97% */
  --pop-in: 200ms; --pop-out: 160ms; --pop-from: .95; /* a row's detail box: in from .95 at its trigger, out 20% faster; the phone's menu uses the two times too (AH-283) */
  --slide-dur: 300ms; --stretch: 1.12;    /* the tab mark's slide, 12% wider at its half way */
  --scroll-weight: 150ms;                 /* the wheel's catch-up time constant */
  --pulse-dur: 600ms;                     /* a success's ring, once */
}
```

`motion.js`, `home.js` and `transition.js` read these with `getComputedStyle`, so changing a value here changes the CSS
and the JavaScript at once, and `tools/test_site.mjs` reads the same lines from `styles.css` for its time bounds. To make
the cascade slower, raise `--stagger` (for example to `120ms`); to make the slide longer, raise `--reveal-rise` (for
example to `30px`).

Why these values: John, 2026-11-02, "when loading into the website, the transition feels very fast, which seems like
I'm rushing the user" and "the transitions for all the titles, descriptions, and buttons are not too fast". The
entrance went from 900 to 1400 ms with steps of 160 ms (was 90), the reveal from 700 to 1100 ms and the stagger from 50
to 90 ms (AH-90). The last hero block now starts at 350 + 3 x 160 = 830 ms and rests by 2.23 s.

## The first load: the bar, then the hero (AH-90)

John, 2026-11-02: "the Anomaly Hunter title slides in from the left, and the products, checks, privacy and security,
support and download slide in from the right... the very top where it says free for Windows... slides in from the left
side." On the first load only (`data-ah="enter"`), `motion.js` flies in, `--enter-bar-step` apart: the notice line's
text and the brand from the left, then the five links from the right, leftmost first (rightmost first ran a waiting link over its settled neighbour); the hero's blocks follow
`--enter-lead` later, in page order, `--enter-step` apart. Each is a WAAPI animation of `--enter-dur` on `--ease-out`,
from `--enter-shift` away and see-through. On the first load the page's headline (its `h1[data-enter]`) does not
fly in (AH-406): the stylesheet draws it at its resting place, opaque, from the first paint, and `motion.js` leaves it
there; the blocks after it keep their steps, as if it still took its turn. Why: the main text never waits for a script
and is never off its place. Held see-through until `motion.js` ran (after the deferred scripts, then `--enter-lead`), a
slow phone first showed it at 2089 ms against a 2000 ms budget; held 120 px to the left and opaque instead, it sat
clipped at the screen's edge for 0.9 s, worse than late. A page brought in by a transition still flies its headline in
under the curtain. The bar clips its own overflow (`overflow-x: clip`), so a link sliding in
from past the edge never makes the page scroll sideways. The bar stays mounted across page changes, so it never plays
again; its links stay plain links that land at once.

## The reveal item

### HTML

Mark each block with `class="reveal-item"` and the parent whose children should cascade with `data-reveal-group`.
An item's group is its nearest `data-reveal-group` parent; items with none form one group per page. A group of list
rows (a table's rows, a list's items, a ledger's cells) is `data-reveal-group="rows"` and steps `--stagger-row` (30 ms)
apart; headings, ledes and blocks keep `--stagger` (90 ms) (AH-138). On the home page: the short checks' list, the
proof figures and the install steps' `ol` (the checks table's `tbody` on checks.html, the IT ledgers on support.html and
code-signing.html since AH-159); on support.html the questions; on privacy.html and
terms.html the contents lists.

```html
<!-- the checks table (AH-98): each row rises in its turn; a table row can be a reveal item, and its .rule hairline is
     placed against the row (position: relative on the tr) -->
<table class="checks-table">
  <tbody data-reveal-group="rows">
    <tr class="reveal-item"><th scope="row"><span class="rule" aria-hidden="true"></span>Reconciliation</th><td>Totals that don't add up.</td></tr>
    <tr class="reveal-item"><th scope="row"><span class="rule" aria-hidden="true"></span>Keying errors</th><td>A figure typed ten times too large.</td></tr>
  </tbody>
</table>
```

### The first mark (blocking, in `<head>`)

```html
<script src="boot.js"></script>
```

```js
// boot.js: runs before the first paint, so pending items are hidden from the very first frame (no flash)
(() => {
  const html = document.documentElement;
  html.setAttribute("data-js", ""); // stays for the whole visit; the CSS hides items only under it
  // if the reveal script never ran (blocked, failed to load), show everything: never stuck hidden.
  // (the site checks window.AH, which motion.js defines)
  addEventListener("load", () => { if (!window.revealReady) html.removeAttribute("data-js"); });
})();
```

### CSS

```css
@media (prefers-reduced-motion: no-preference) {
  /* waiting: --reveal-rise below its place, see-through, already on its own GPU layer */
  html[data-js] .reveal-item:not([data-revealed]) {
    opacity: 0;
    transform: translate3d(0, var(--reveal-rise), 0);
    will-change: transform, opacity;
  }
  /* seen: rise into place after the item's own delay, set by the script as transition-delay (never a custom
     property: a --d set on a checks-table row restyled its text and laid the page out once mid-reveal, AH-399) */
  html[data-js] .reveal-item[data-revealed] {
    transition: opacity var(--reveal-dur) var(--ease-out),
                transform var(--reveal-dur) var(--ease-out);
  }
  /* landed: let the layer go */
  html[data-js] .reveal-item[data-revealed]:not([data-settled]) { will-change: transform, opacity; }
}
@media print { .reveal-item { opacity: 1 !important; transform: none !important; } }
```

Opacity, not `display: none`, so the text is always in the page: Ctrl+F finds it and screen readers read it.

### Vanilla JS

A standalone version of what `site/motion.js` does (the site's copy adds the hero entrance, page transitions and the
scroll fallback).

```js
(() => {
  window.revealReady = true; // tells the first mark's load check that the reveal is running
  const css = getComputedStyle(document.documentElement);
  const ms = (name) => parseFloat(css.getPropertyValue(name)); // the tokens are written in ms: "90ms" reads as 90
  const STAGGER = ms("--stagger");                              // stagger speed: change --stagger in the CSS
  const CAP = parseFloat(css.getPropertyValue("--stagger-cap"));
  const DUR = ms("--reveal-dur");                               // slide distance: change --reveal-rise in the CSS
  const items = [...document.querySelectorAll(".reveal-item")];
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let io = null, tail = null;

  // one batch = the items one look at the screen revealed; they let go of will-change together when the last lands
  // (will-change: transform going back to auto lays the page out once, so once a batch and never mid-reveal)
  function reveal(batch) { // [[element, delay], ...]
    let left = batch.length;
    const settle = () => batch.forEach(([el]) => el.setAttribute("data-settled", ""));
    for (const [el, delay] of batch) {
      for (const o of [io, tail]) if (o) o.unobserve(el); // once: scrolling away and back never hides it again
      el.style.transitionDelay = delay + "ms";            // the cascade: 0, 90, 180 ... ms
      el.setAttribute("data-revealed", "");
      el.addEventListener("transitionend", function landed(e) {
        if (e.propertyName !== "opacity") return;
        el.removeEventListener("transitionend", landed);
        if (--left === 0) settle();
      });
    }
    setTimeout(settle, Math.max(...batch.map(([, d]) => d)) + DUR + 150); // if a transitionend never comes
  }

  // the items that came into view together, per group, in page order, STAGGER apart, held at the cap
  function cascade(els) {
    const groups = new Map();
    for (const el of els) {
      const g = el.parentElement.closest("[data-reveal-group]") || document;
      groups.set(g, [...(groups.get(g) || []), el]);
    }
    return [...groups.values()].flatMap((g) => g.map((el, i) => [el, Math.min(i, CAP) * STAGGER]));
  }

  // reduced motion or no observer: everything at once (the CSS hides nothing under reduced motion anyway)
  if (still || !("IntersectionObserver" in window)) { reveal(items.map((el) => [el, 0])); return; }
  const look = (entries) => {
    const seen = entries.filter((e) => e.isIntersecting && (e.intersectionRatio >= 0.15 || e.intersectionRect.height >= 0.15 * e.rootBounds.height)).map((e) => e.target);
    const past = entries.filter((e) => !e.isIntersecting && e.boundingClientRect.bottom <= e.rootBounds.top).map((e) => [e.target, 0]);
    if (seen.length || past.length) reveal([...past, ...cascade(seen)]);
  };
  const threshold = [0, 0.05, 0.1, 0.15];
  io = new IntersectionObserver(look, { threshold, rootMargin: "0px 0px -8% 0px" }); // rise once above the bottom 8%
  tail = new IntersectionObserver(look, { threshold }); // the page's last blocks may never get that high
  const end = document.documentElement.scrollHeight - innerHeight * 0.08;
  const top = (el) => el.getBoundingClientRect().top + scrollY; // the waiting pose already includes the rise
  items.forEach((el) => (top(el) + 0.15 * el.offsetHeight > end ? tail : io).observe(el));
})();
```

Items already on screen at load get the observer's first report and rise at once, still staggered. Items above the
screen are shown at once. A jump straight past blocks (an `#anchor`, a restored scroll, the End key) crosses no
threshold, so the observer never reports them: `site/motion.js` shows the ones left above the screen when the scroll
ends (`scrollend`, once a gesture, not a scroll listener), and reveals an `#anchor`'s target, and everything before it,
straight away on load and on `hashchange`, so a jump always lands on something visible. The last blocks of a page,
which may never get above the bottom 8% of the screen, are watched against the whole screen instead.

A reveal item inside a block that is still waiting for its entrance (support.html's answers and form fields) starts
rising when that block is a quarter of the way in, never unseen inside a block that is still see-through. The footer's
items reveal like the rest; `transition.js` keeps their reveal when it updates the footer for a new page.

### The card lift (AH-91)

John, 2026-11-02: the checks' heading "has that premium animation... as if it was face down and then it is being
lifted up like a deck of cards". A `.reveal-item.lift` waits as `perspective(900px) rotateX(-95deg)` hinged on its
bottom edge (`transform-origin: 50% 100%`, `backface-visibility: hidden`: tipped just past flat, its back never shows)
and turns up to face the reader over `--lift-dur` on `--ease-lift` (a cubic ease-out: on `--ease-out` 80% of the turn
happened in the first 300 ms and read as a snap), through the same IntersectionObserver as every
reveal, so it plays when the glide brings it into view. It moves `transform` only: the `data-depth` drift keeps the
`translate` property. In perspective the waiting heading reaches past the screen's edge, so the dark band clips its
own sideways overflow.

### What the tests hold it to

At 1440 x 900 (`tools/test_site.mjs`): the table's first row is on the first screen since AH-193 and rises at load;
before scrolling, a row of the checks table below the fold has opacity 0,
`translateY` equal to `--reveal-rise` and `will-change: transform, opacity`; after it is scrolled into view the table's 8
rows (all 8 on one screen: rows padded 16 and 20 px, AH-98; 12 and 16 since AH-148, whose measure gave them more lines) rest at opacity 1
with no transform, with transition delays 0, 30, 60, 90, 120, 150, 180, 180 ms (list rows, AH-138; the headline, fact
and lede above them 0, 90, 180); once landed `will-change` is `auto`;
the observer has unobserved them and a trip away and back does not hide them; a Chromium trace of the reveal has no
Layout event from the scroll to the last `transitionend`. With JavaScript off, or `motion.js` failing to load, every
block is shown in place. With the deferred scripts 1.6 s late, no block ever goes from visible to hidden.

The rest of the promises, all in `tools/test_site.mjs --browser`:

- Entrance: 60 ms after load the hero's headline is at rest and opaque (AH-406), the sheet below its place, the notice line and the
  brand left, the five links right; everything at rest by `--enter-lead` + 4 x `--enter-step` + `--enter-dur` + 150 ms
  (2.54 s), also at 20 frames a second; the bar's entrance never replays on a page change.
- Skeleton: below the fold the sheet waits with bars inside their cells and no light moving; framed on screen it plays
  one sweep, and the attribute is gone 1.3 to 2.4 s later with every value coloured again; CLS 0; a press ends it at
  once; none under reduced motion or on a visit back. Scrolled by hand to 30% in view it still waits, at 70% it plays;
  after "See what it finds" it is still waiting when the glide arrives and is gone 1.2 to 2.6 s after.
- Download: with GitHub's answer 1.2 s away, the list shows its bars (the exact fallback markup still inside `#sha`
  and `#rel`) until the answer, good or a 403; an instant answer still shows them for 650 to 1200 ms; none on a visit
  back.
- Glide: at 1440 x 900 and 1280 x 900, 300 ms after the click the scroll is strictly between start and end; it arrives
  in 1.5 to 3 s with the sheet and its button centred below the bar and the checks below the fold, focus on the sheet,
  and no frame asked for afterwards; on to the checks in 2.3 to 3.7 s, the heading seen part-turned on the way and at
  rest after; a wheel ends a glide; with reduced motion the link jumps.
- Filters: the pressed filter is filled, a hovered one's fill is seen part-way and then whole; a click leaves exactly
  one `aria-hidden`, `inert` copy with no ids, turning at 300 ms and gone within a second, while the real rows already
  show the new filter and the real panel has no transform; none under reduced motion.
- Podium: at 1440 and 390 px every coloured cell, hovered, is scaled 1.05 to 1.2, raised, under the pointer, inside its
  scrolling frame, its shadow at opacity 1.

## Scroll-linked decoration

Two decorations follow the scroll bar: the gold hairline on top of a check or a step (`span.rule`, drawn
across with `scaleX`; gold-hi on the navy band, the dark gold on paper since AH-193, navy kept for frames) and the drift of section labels and headlines (`data-depth`, moved with `translate`, so it never
fights the reveal's `transform` on the same headline). In browsers with scroll timelines, CSS does all of it:

```css
@media (prefers-reduced-motion: no-preference) {
  @supports (animation-timeline: view()) {
    html[data-js]:not([data-scroll="js"]) .rule {
      animation-name: draw; animation-fill-mode: both; animation-timing-function: var(--ease-out);
      animation-timeline: view();
      /* drawn from 10% to 50% of the way through the screen, 4% later for each column (--col): a row draws like a sentence */
      animation-range: cover calc(10% + var(--col, 0) * 4%) cover calc(50% + var(--col, 0) * 4%);
    }
  }
}
@keyframes draw { from { transform: scaleX(0); } to { transform: scaleX(1); } }
/* depth: zero where the element sits mid-screen, linear in the scroll (a parallax); --depth is .03, since at .05 a
   two-line headline near the top of the screen came 26 px down onto the lede under it (AH-132) */
@keyframes drift { from { translate: 0 calc(var(--depth) * (-50vh - 50%)); } to { translate: 0 calc(var(--depth) * (50vh + 50%)); } }
```

Where `CSS.supports("animation-timeline: view()")` is false, `motion.js` sets `data-scroll="js"` and plays the same
keyframes itself: one passive scroll listener asks for at most one `requestAnimationFrame`, and that frame poses every
decoration (a few sums each, written only when a pose changes, so those held at an end of their range cost nothing),
through two custom properties the CSS turns into transforms. It posed only those an IntersectionObserver reported near
the screen, but an observer sees an element where its own drift has moved it, and the IT headline kept a far-end pose
after a trip to the page's end and back (AH-98):

```css
html[data-scroll="js"] .rule { transform: scaleX(var(--p, 1)); }
html[data-scroll="js"] [data-depth] { translate: 0 var(--drift, 0px); }
```

The fallback uses the timeline's own geometry (view progress inset by the page's `scroll-padding-top`) and the same
cubic-bezier, so its poses match the CSS ones (worst measured difference 0.003 in `scaleX`, 0.03 px in drift). No frame
is requested once the scrolling stops. Content is never scroll-linked. The WebGL field behind the page also follows
the scroll, through the same frame. It moves at full strength in the hero and on the navy band; under the prose, lists
and tables of the other sections it fades out on a still layer of plain paper (`.calm::before`, z-index -1 in its wrap,
96 px past the block above and below, and sideways as far as the screen allows up to 96 px, masked to nothing over that
reach; 32 px left pale rectangles with straight edges, AH-138 review), so no contour line crosses body text (AH-98). That layer
never moves or redraws, and works the same on a software renderer, where the field is one still picture.

## The sample sheet (AH-89, AH-92)

**The skeleton.** John, 2026-11-02: "a skeleton loader... perfectly aligns with the geometric shapes in design
placements of our website... Do not make it too long, but also don't make it too short, but make it very noticeable."
The skeleton is the real table, so it is aligned by construction. While `#preview[data-loading]`, every value keeps its
place with no colour (`color: transparent`, never a layout change) and an `::after` bar sits over the exact box of its
text (measured by `home.js` into `--sk-x/y/w/h`): each cell, each count and each key line. CLS stays 0. It waits until
the sheet is 60% on screen, or covers 60% of a screen it is taller than (a phone), read from the layout each time an
IntersectionObserver reports a step; if the sheet is entering, until its entrance is a third of the way. While a glide
runs it waits for the glide to end (AH-99, John 2026-11-02: at 30% it played on the way down and had mostly finished
by the time the visitor arrived): `motion.js` sends `ah:glide-start` and `ah:glide-end` on `document` and answers
`AH.gliding()`, and the end, on arrival or cut short by a wheel, asks the same question again. Then one band of light (an `::after` moved by `transform` in the `sweep` keyframes, which exist only while it
plays) crosses it in `--skeleton-dur`, and the rows land `--land-step` apart: a row's bars fade over `--land-fade` as it
settles its last 5 px. About 2.2 s in all, once a visit. A press anywhere on the sheet ends it at once. Never over
values someone may already have seen (late scripts, a visit back), never with reduced motion or without `motion.js`.

**The download's facts.** While GitHub's answer is really on its way (not kept from earlier in the visit), the list
`dl.anchor` gets `data-loading`: bars over the SHA-256 and the release line, a band of light crossing the list. Never
inside `#sha` or `#rel`, whose markup is all the answer may change. At least 700 ms, so it never flashes; at most 6 s,
then the page's own defaults stay.

**The filters' fill.** John: "when I hover over it, it turns to navy blue but not instantly... fills up blue from the
left side to the right side at a relatively fast pace". A colour can't move on the GPU, so the fill is a `::before`
growing by `scaleX` from the left over `--fill-dur`. It lies over the label in `mix-blend-mode: difference`: `#E3D3AC`
less the paper (`#EFECE4`) is the navy `#0C1938` exactly, and less the navy text it is a light gold, so the label reads
at every frame, half on paper and half on navy. The pressed filter stays filled. The tabs get the same sweep as a gold
line under them on hover; the chosen tab's line is one shared mark that slides from tab to tab (AH-138, below).

**The page turn (removed).** John, 2026-12-04 (AH-301): "remove the book flipping thing when flipping tabs. Kind of
throwing me off a little bit." The sample's tabs and filters now change the panel at once: no copy of the old panel, no
`rotateY`, no `--turn-dur`. This overrules rulebook M21 and R13. `tools/test_site.mjs` watches every frame of every tab press
for a rotation.

**The podium.** John: "when I hover over the highlighted data... it enlarges up, not too much, but at a fairly
noticeable size... like stepping up to a podium". A coloured cell steps up 3 px and grows 13% over its neighbours in
`--podium-dur`; a shadow layer under it fades in (its `opacity`; the `box-shadow` itself never moves).

## The glide (AH-91)

John, 2026-11-02: "When pressing the See sample button... it seems like I'm being teleported... I want it to very
leisurely and smoothly scroll me down automatically to the sample page... I only want it to scroll to see the sales
spreadsheet", and a button under it that goes on to the checks, "slow enough where you can see everything unfold".
`a[data-glide]` links scroll with one `requestAnimationFrame` loop that runs for the glide only, by the clock, on
`--ease-in-out`: `data-glide="frame"` centres the sheet and the "See every check" button under it in the room below the
sticky bar, with the checks still below the fold (1.6 to 2.4 s by distance; on a phone, where it cannot fit, the
sheet's top goes to the top); `data-glide="top"` puts the checks' section just under the bar (2.4 to 3.2 s). A wheel, a
touch, a key or a press ends it where it is. The checks table's "Row 17" link is `data-glide="frame"` too: it frames
the sample's own row (AH-98). Each glide sends `ah:glide-start` and `ah:glide-end` (detail `{ target,
arrived }`) on `document`, and `AH.gliding()` is true while one runs: the sheet's skeleton waits for it. On arrival the target takes focus without scrolling and the address gets
its `#hash` through `history.pushState`, never `location.hash`, which would fire the anchor rule above and show every
item at once. With reduced motion the link jumps as any anchor does; without JavaScript it is a plain anchor. The bar's
and the notice line's links are not glides: they still land at once.

## Loading order

1. HTML, `styles.css` and the font (preloaded, `font-display: swap`) block the first paint; `boot.js` is 0.5 KB.
   `motion.js` is preloaded too (AH-193), so it arrives beside the stylesheet instead of after it with the other
   deferred scripts, and runs the moment parsing ends: on the slow phone the headline shows at 1.6 s, not 2.25 s, and
   its budget is 2,000 ms. Every page's first visit is held to a gzipped byte cap in `tools/test_site.mjs`.
2. The headings and text paint first. The bar's and the hero's blocks are held for their entrance by `data-ah` and
   fly in from `motion.js` (WAAPI, on the compositor); if the scripts are later than 1.4 s, `boot.js` shows the blocks
   and the entrance is skipped rather than replayed over them. The 1.4 s is a deadline for the entrance's start; the
   entrance itself rests by about 2.2 s.
3. The deferred scripts run in order (`motion.js`, `field.js`, `home.js`, `support.js`, `transition.js`).
4. The WebGL field is the heavy part. It is built after `load`, in `requestIdleCallback` (a 200 ms timer where that is
   missing), so its shader compile never delays the text. On a software renderer (SwiftShader, llvmpipe) it draws one
   still frame at half size and never redraws on scroll: every long task of a scroll used to be a commit waiting on
   that renderer. On a real GPU it stays scroll-linked, with the pointer bend and the dark-band inversion.
5. GitHub Pages gzips the text files; the sources stay readable, with no build step.

## Exceptions, and what is left of the old timing systems

- The page curtain (`transition.js`) clips the two pages with `clip-path`. It is the one animated property that is not
  a transform or an opacity: nothing else can split the screen along a moving edge so that no text is drawn over text.
  It runs for 800 ms on `--ease-out`; the new page's entrance starts when the edge is halfway across (81 ms on that
  curve, computed from the curve), and the old page is removed when all three curtain animations have finished, with a
  timer only as a fallback.
- The glide and the wheel's catch-up are the `requestAnimationFrame` loops outside the scroll reader and the field: a
  scroll position cannot be animated by CSS or WAAPI. Each asks for frames only while it runs.
- The Copy button's two icons crossfade with a blur (`filter`, AH-138): the static test allows `filter` only in a rule
  whose every selector is a `.copy-btn`'s `.ico`, and in no other transition and no keyframes. Two 16 px icons, for 200 ms.
- The field's pointer bend (`field.js`) chases a moving target, so it is an exponential approach with a 220 ms time
  constant by the clock, not a fixed-length curve.
- The old hand-coded expo, cubic and quadratic curves in `motion.js` and the curtain's `cubic-bezier(.77, 0, .18, 1)`
  are gone.

## AH-138: John's motion list (2026-11-06)

John: "ease-out for entrances; dropdowns 150-250 ms; list rows stagger 30 ms; buttons scale to 0.97 on press; a moving
knob stretches 12%; stagger when details settle; arcs for object movement; a pulse confirms success; ease-in-out for
on-screen movement; popovers start at scale 0.95, come in from their trigger and go out to it; no spring or bounce;
never tween what the hand drives; exits about 20% shorter than entrances; the new state comes in as the old leaves;
masks for reveals and colour changes; icons crossfade with scale and blur; rubber band past drag limits; one shared
element reused across shared objects; and a heavy wheel scroll". Nothing of it plays under `prefers-reduced-motion`.

| Rule | Where it lives on the site |
|---|---|
| Ease-out for entrances | `--ease-out` on every arrival: the entrance, the reveal, the popovers, the press, the fills, the pulse |
| Ease-in-out on screen | `--ease-in-out` on what moves across the screen from rest: the glide, the tab mark |
| Dropdowns 150 to 250 ms | `--pop-in` 200 ms: the phone's menu and a row's detail box (the menu took 350 ms before) |
| Exits 20% shorter | `--pop-out` 160 ms (0.8 of `--pop-in`); the button fill goes back in 0.8 of `--fill-dur`; the Copy icons return over `--pop-out` |
| Popovers from their trigger, from 0.95 | the phone's menu no longer pops from its button: since AH-283 it grows out of the bar (the section at the end); the detail box grows from its row's button's centre and a copy of it (no ids, `aria-hidden`, `inert`) shrinks back there while the box itself is already hidden |
| Stagger when details settle | the detail box's head and each line of its details settle 4 px up, `--stagger-row` apart |
| List rows stagger 30 ms | `data-reveal-group="rows"` steps `--stagger-row`; the skeleton's rows land `--land-step` (30 ms) apart |
| Buttons scale to 0.97 | every element with a pressed look settles to `--press` over `--press-dur`, the gold line kept in every mode |
| Masks for colour changes | a button's hover colour is a layer drawn across by `scaleX` from the left (the main button's navy under its label, the outlined buttons' difference fill over theirs, as the filters'); the hairlines and fills already draw by `scaleX` from an edge |
| Masks for reveals | the hairlines (`span.rule`) and the filters' and tabs' lines draw from an edge by `scaleX`; the page curtain is a moving clip |
| The new state comes in as the old leaves | the detail box (its copy leaves as the real box is gone), the curtain |
| One shared element | the tabs' gold line is one `span.tab-mark`, the same node for every tab, posed by `translate` and `scaleX` |
| A moving knob stretches 12% | the tab mark, half way between two tabs, is the two widths' average times `--stretch` |
| Arcs for object movement | only where something travels in two directions: the tab mark between tabs on two lines (text at 200%), lifted a fifth of the rise at its half way. Nothing else on the site moves along two axes at once |
| A pulse confirms success | the Copy button's gold ring, once, `--pulse-dur`; the forms' result box, a ring a few pixels out each time it appears (CSS alone: an element that starts being drawn starts its animation) |
| Icons crossfade with scale and blur | the Copy button's copy icon and check (opacity, scale .6, blur 4 px) |
| No spring, no bounce | every `cubic-bezier` keeps y1 and y2 within [0, 1] (static test); the wheel's catch-up is an exponential approach that never passes its target |
| A heavy wheel | below |
| Never tween what the hand drives | touch and pen scroll the page 1:1 (the wheel's catch-up is for a fine pointer that hovers only); there is no drag on the site |
| Rubber band past drag limits | there is no drag on the site, and a finger's scroll is the browser's own, with its own overscroll at the ends |

### The heavy wheel

A mouse wheel moves a target (a notch's `deltaY`, lines times 16 px, pages times the screen) and the page eases after it
by the clock: each frame `y += (target - y) (1 - e^(-dt / --scroll-weight))`, `dt` capped at 64 ms, so it is slightly
behind, fluid, and never passes the target. Within half a pixel it lands and asks for no more frames. `motion.js` does it
only where `(hover: hover) and (pointer: fine)` matches and never under reduced motion; it leaves the wheel to the
browser for a zoom (Ctrl, Cmd), a sideways or Shift wheel, a wheel over a field (`textarea`, `select`, `input`,
`contenteditable`) or over any box that can still scroll that way, and on a page too short to scroll. A key, a press, a
touch, a glide, a page change, or a scroll it did not make (the scrollbar, find, an anchor; more than 2 px from where it
put the page) ends it where it is. The wheel that ends a glide only ends it: it scrolls nothing. `AH.smoothing()` is true
while it catches up. Decoration stays a pure function of `scrollY`: it follows the page wherever the page is.

What the tests hold it to (`tools/test_site.mjs`, the AH-138 block): 400 px of wheel from rest is on its way 50 ms later,
rises every frame, never passes its target, arrives within 1.5 s, and no frame is asked for in the second after; PageDown
ends it; with reduced motion, and on a touch phone, the wheel scrolls the browser's way; over the support form's full
message box the box scrolls and the page does not. The same block holds the press (0.97 held, 1 let go, the line in
every mode), the main button's fill (seen part way, then whole; no layer under reduced motion), the menu (its surface in over
`--pop-in` and out in 0.8 of it, drawn and inert while leaving, then gone; since AH-283 it grows out of the bar, not from
its button) and the detail box (from .95 at its trigger, out in 0.8 of the time, drawn while leaving, then gone), the tab mark (one node, 250 to
350 ms, its widest at the average times 1.12, at rest under the chosen tab; none moving under reduced motion), the
Copy button (hidden without a script; it copies the line, crossfades with a blur, pulses once and says Copy again 2 s
later; refused, it selects the line and says to press Ctrl+C) and a group of blocks still 90 ms apart.

### Fix round 1 (a blind design review, 2026-11-06)

- The phone's menu lies over the page under the bar (`position: absolute` in the bar's wrap, the bar's own paper and a
  hairline under it): opening it moves nothing below, and "Checks" lands on the checks.
- A detail box carries a still shadow (`box-shadow`, never animated), so it reads as lying over the sheet.
- An answer that opens (`<details>`: the questions, "Want to check the file first?") settles its blocks 6 px up and in,
  `--stagger-row` apart, over `--pop-in` (`motion.js`, on `toggle`); closing is at once; none under reduced motion.
- The main button's navy covers its 2 px border too; a filter clears the other rows' marks; the Copy label keeps the
  width of "Copied"; a tap shows no browser highlight over the gold pressed line.

### Fix round 2 (a second blind design review, 2026-11-06)

- The phone's menu closes as a popover does: on a press outside it and its button, and once the page has scrolled more
  than 8 px from where it opened, each time through the same exit. Its links are 44 px targets, and the open sheet has a
  still shadow.
- Not taken: the review asked a page change by a link to open at the very top with the notice line shown. The header
  stays mounted over the curtain, so it dropped 36 px at the swap; the first review praised that it stays put, so a page
  change keeps the header where it was (S4 holds that, from the bottom, from 400 px and from 10 px).
- The phone's download bar also hides while the contact form is on screen or focus is in a form.
- The notice line balances its two lines on a phone, so "Download" is never alone; at 1280 x 720 the hero starts higher,
  its buttons and note 8 px or more inside the screen.

## AH-146 and AH-147 (John, 2026-11-07, two iPhone recordings)

- **The phone's menu stays open.** On iPhone Safari the open menu showed its links only while it popped in, then lost
  them under the bar's `overflow-x: clip` (kept for the first load's links sliding in from past the right edge) while the
  Menu button stayed dark. Chromium never clipped it. On a phone the bar now clips nothing (`overflow: visible`): there the
  links wait in the closed menu through the first load, and the brand and the notice line come from the left, so no frame
  scrolls sideways (`tools/test_site.mjs` samples the first 3 s at 320 and 390 px, and 320 px with text at 200%).
- **The Scanning tab plays once.** It looped the pane's three words and refilled its bar forever, so at 100% it was
  "still scanning and jumping from step 3 to 2". Now choosing it plays one run, as the pane does: "Step 1 of 3: reading
  your sheet…" with the bar empty; the bar fills once by WAAPI (`scaleX`, about 1.1 s on `--ease-in-out`); "… 100%" when it
  is full; "Step 2 of 3: checking 16 rows…" 0.4 s later; 1.2 s after that the sheet turns to its findings. The list marks
  the step it is on (`aria-current="step"`) and the ones done. Another tab, Scanning chosen again or the page leaving ends
  the run; with reduced motion the bar jumps and the sheet does not turn. The bar's old infinite `fill` animation is gone.


## AH-148 (John, 2026-11-09): alive, human, and easy to read

John: make the website "feel more immersive, alive, less AI and human ... fun to scroll and look at, while keeping
technical data simple and easy to read for non technical people", through his list below. Every rule above still holds:
only `transform` and `opacity` move (the counts change text, not a CSS property), nothing loops, nothing draws while idle,
and under `prefers-reduced-motion` nothing below moves. `tools/test_site.mjs` holds each one (its static AH-148 block reads
the font's own numbers from the woff2; its browser AH-148 block measures the rest).

| Principle | Where it lives |
|---|---|
| Kerning | the woff2 has kern pairs (GPOS `kern`); `font-kerning: normal` on every element, `!important` because each `font:` shorthand resets it to `auto` (where Safari may skip it) |
| Optical centre | `text-box: trim-both cap alphabetic` on `.btn`, `.m-close`, `.menu-btn`, `.copy-btn` and the tabs: the capitals, not the font's ascent and descent, are the box that is centred; each keeps its min-height (`.m-close` 28 px, its old height). The download arrow measures 0.29 px from its label's capital middle, so it needs no nudge |
| Tabular numbers | the woff2 has `tnum`; a detail box's values, the verdict (after its `font:` shorthand), the scan steps, the case studies' scope, and the counts already had it |
| Layout shift | two "Plus Jakarta Sans Fallback" faces (Arial, Helvetica, Liberation Sans or Arimo; regular to 549, bold from 550) second in `--sans`, scaled to the font: `size-adjust` 104.02% and 101.64% (the average advance over the pages' own text, against Arial's), each override the font's ascender 1038, descender 222 and line gap 0 over it. With the font 1.5 s late, the swap shifts nothing (at most 0.01) at 1440 and 390 px, and the page's text set in the fallback is within 2% of its width. That width is measured at 200 px (AH-410): Chromium on Windows sets hinted Arial at a whole-pixel size with whole-pixel advances, so at 20 px the bold face, asked for at 20.33 px, measured exactly Arial Bold at 20 px, and the same faces read 1.023 and 0.979 of the font (16 px: 0.978 and 0.966), a rounding that changes sign from size to size and no `size-adjust` can follow; at 200 px it is under 0.3% and they read 1.000 and 0.999, the fonts' own metrics. Each weight already has its own face (Arial, Arial Bold): a family's weight 800 alone would find Arial Black on Windows, 1.15x Arial Bold's width |
| Tracking | unchanged: every letter-spacing is `normal` or the column heads' small capitals, never negative |
| Optimistic update | the Copy button says Copied, with its check and its pulse, at the press; a clipboard that refuses takes it back to the selected line and "Press Ctrl+C" |
| x-height | the mono font at the sans's x-height (`font-size-adjust: .536`, OS/2 sxHeight) on code, the checks' values and the facts' and steps' code (said after each `font:` shorthand); the PowerShell line at `--fs--1`, not 12 px |
| Touch target | on a phone every link, button and field outside a sentence is 44 px tall: a row's button, Copy, Close (44 wide too), the brand, the contents, the support form's box; the notice's, the footer's and the checks' "Row N" links grow by padding an equal negative margin takes back, so no line moves |
| Leading | a privacy or terms `§` heading at 1.05 (at .95 its two lines touched) |
| Origin-aware animation | already: a detail box grows from its trigger (AH-138); the phone's menu grows out of the bar it hangs from (AH-283) |
| OKLCH | the brand colours stay hex (the difference fills' arithmetic needs them exact); the tints made from them are `color-mix(in oklch, ...)`: a hovered row, its flagged cells' darker wine (its hue kept), the skeleton's bars, the turning page's shade. A browser without `color-mix` gets the same mixes as hex (`@supports`) |
| Widow | `text-wrap: pretty` on paragraphs, list items, a list's values and the questions; `balance` on `h3` and the checks' names |
| Safe area | the notice line's text, the skip link and every page's footer keep clear of a notch and the home bar |
| Stagger | already: blocks 90 ms apart, list rows 30 |
| Line length | `--measure: 40ch` on the questions' answers, the steps' aside and the privacy and terms text: this font's zero is 1.58 average letters wide, so 40ch is about 63 letters and no line passes 75 (counted per rendered line at 1440). A table cell cannot take a max-width, so the checks' second column (to 44ch, about 69 letters, so its eight rows, now padded 12 and 16 px, still rise together on one 1440 x 900 screen) and privacy's middle one grow their right padding instead (a cell's percentage padding is of the table) |
| Affordance | a link thickens its underline on hover and on keyboard focus, the contents' links are underlined then, the header keeps its bar; the whole finding's row takes the hover, its flagged cells too; the filters' label says "Show findings by type" |
| Combo box | the two forms' choices are the browser's own `select`: nothing to build |
| Interruptible animation | the phone's menu closed while it opens, or opened again while it closes, goes on from its pose: it is CSS transitions on its state, which the browser retargets from where they are (AH-283; AH-148 did it with an animation moved along its curve). A detail box closed while it grows leaves from the pose it reached (its lines frozen as they were, the exit that share of `--pop-out`), and opened again while its copy leaves, grows from the copy's pose |
| Shared element transition | a checks-table "Row 17" link and the sample's row 17 share one gold frame (`span.row-mark`, the sample's `--gold`): when the link's glide lands on the row, the frame shows for 600 ms and fades, once, opacity only; while the link is pointed at or focused and the row is on screen (a tall screen), it shows round the row |

Alive, and still plain to read:

- **The proof strip counts.** As each figure rises into view (its opacity transition starting, so never unseen and never
  twice), "199 of 201" counts from "  0 of 201" over 900 ms on `--ease-out`, the first number padded with figure spaces
  so the rest of the line holds still, ending on exactly the page's text. That text is in the page every frame,
  see-through under the counting figure, which `styles.css` draws from `data-tick` with an empty alternative text
  (`content: attr(data-tick) / ""`): a screen reader, a find and a copy meet the final value. Without JavaScript the page
  is as it was; under forced colours the copy is not drawn.
- **A filter's count ticks** to its new value over 250 ms when a tab changes it, the same way: its text is the new value at
  once (the tests and readers read it straight after the click), the drawn figure catches up, and a tab chosen mid-tick
  goes on from the figure shown.
- These are the one more frame loop (text, not a property the GPU can move): it runs while a figure counts and stops.
- **Plain words where a visitor got lost:** "Not flagged: a jump that comes back at regular gaps", the proof strip's "27
  test sheets" and "42 more test sheets it had never seen" (its figures still read from the record), a detail box naming
  its checks as the filters do. Two phrases stay because a test holds them as the engine's own: "a cycle of 7, 12, 24, 52
  or 168 rows" (`detectors.CYCLES`) and "Gender: rows flagged even across groups (2.0% to 3.0%, within normal variation)"
  (the fairness report's sentence), both in `test_site_sample.py`.

### Fix round 1 (a blind design review, 2026-11-10)

- **A question's chevron turns** when it opens: the summary's `::after`, two 2 px edges of an 8 px square, rotated from
  45 to -135 degrees (pointing down, then up) over `--pop-in` on `--ease-out`, `transform` only; under reduced motion it
  jumps. The "Question / Answer" bar and the "Open" box are gone, on the home and the support page alike.
- Nothing else moves: the case studies' cards stretch to one height in CSS, the home page's form starts beside the
  section's heading on a wide screen, and on a phone the sample's Finding column is pinned to the table's right edge
  (`position: sticky`), the values sliding under it as the table is swiped.

### Fix round 2 (a second blind design review, 2026-11-10)

- **A detail box never covers its row.** It opens under its row, above it where it would pass the findings' bottom, or,
  with room on neither side (row 22 at 1440 px), beside the row's flagged cells, level with the row, in the widest
  stretch of the findings they leave. The pop-in from the button at 0.95, its stagger and its interruptible exit are as
  they were. When it opens, the page moves by the least that shows it (its head first where it is taller than the
  screen, clear of the sticky bar and of the phone's download bar), gliding with motion and jumping under reduced
  motion; focus moves to Close without a scroll of its own.
- **The phone's sample** no longer pins the Finding to the right: each row is a grid of fixed columns, its Finding a
  full-width line under it, the Row number pinned at the left beside both. The table starts scrolled to its end, so Row,
  Units, UnitCost and Total show whole and OrderDate and Region are a swipe away.
- **Every tab keeps the sheet's height and columns:** each panel is held at the tallest tab's height (measured once, again
  when the width changes or the font arrives), and on a wide screen every column but the Finding is as narrow as its
  widest cell. "See every check" stays where it is.
- **"Want to check the file first?"** wears the questions' chevron and turns it the same way.
- **The phone's download bar** stays down past the download section, over code signing and the footer.

### Final pass (a third blind design review, 2026-11-10)

- **On a phone each tab is its own height.** The tallest tab's height is held only above 760 px, where "See every check"
  stays put; on a phone the old third tab (its verdict and note over the table) is 145 px taller than the findings, and holding
  it left an empty band under row 57. Instead, a tab pressed on a phone moves the page by the least that shows its
  panel's top and half a screen of it (all of Scanning, whose one run had played below the fold), gliding with motion
  and jumping under reduced motion.
  The swipe hint shows on the findings only.
- **"Row N" lands on its flagged cell.** When a checks-table link's glide lands on its row, the table scrolls sideways
  by the least that shows the row's first flagged cell beside the pinned Row number (on a phone it starts scrolled to
  its end, so Row 31's Region was a swipe away); smooth with the glide, at once after reduced motion's jump. The gold
  mark's 600 ms starts at the landing, as before.
- A detail box keeps each sum whole (`.nb`: "170.43 ÷ 2.99" never splits); a line under the filters says a row can be
  flagged by more than one type (All findings 7, the types 10); the case studies' text flows from the top of each
  equal-height card, the room left under the credit; the footer's links take eight of the twelve columns, so the
  support page's seven fit on one line at 1280 and 1440.

## AH-183 (John, 2026-11-17): the sample comes alive (gone with AH-308)

AH-308 (John, 2026-12-04: "really simplify this down") took out what AH-183 added: the sheet's map, the Scanning tab's
lights on it, the fix that lands in its cell (there is no Accept, the engine gives these rows no fix) and the jump's chart of
the Totals. The sample is a 16-row trial balance whose two flagged rows have no fix, so each of those had nothing to show.


## AH-193 (2026-11-18): the unslop pass

Nothing new moves. Every rule above holds; the pass takes out what read as a fault or a template:

- **The band's edge.** The block after the navy band lays its still paper (`.calm`) 96 px past its top, and 47 px of it
  fogged the band's foot at 1280 and 1440. That block clips at its own top (`.band-dark + .section { overflow-y: clip }`),
  so the band ends on navy; the paper still fades sideways and below as above.
- **The hero's buttons.** Above 760 px Download stands alone on its row and the two quieter buttons share the next: a
  zero-height line break after it, and the row gap given to the quieter buttons as their margin, so nothing grows. The
  entrance's order is the page's order, unchanged.
- **The drawn hairlines** (`span.rule`) on paper are the dark gold; they draw by `scaleX` as before.
- **Speed.** `motion.js` is preloaded on every page that runs it (Loading order, above).

## AH-283 (2026-12-03): the phone's menu grows out of the bar; the laptop's one wine mark

John: "the menu grows out of the bar", "the bar stays in reach", "the mark slides". Every rule above holds: transform, translate
and opacity only, `--ease-out` and `--ease-in-out` only, nothing loops, nothing bounces. No new token: the menu and the mark
use the ones that were there.

**The phone's bar** (`max-width: 760px`, with `data-js`) is `position: sticky`, one row of 59 px with its line (60 at most),
the brand left, Menu right (44 px tall). Its `scroll-padding-top` is that height and 8 px (67 px, plus a notch), so an
anchor or a "Row N" glide lands under it. With no script the bar is as it was: it scrolls away and the links wrap into it.

**The phone's menu** is the nav, flush under the bar and clipping (`overflow: hidden auto`). Its paper-and-grain surface is the nav's
`::before`, with a 1 px ink line of its own (below; the bar's own line steps aside while the menu is open or leaving, so the bar
reads as grown taller). It is CSS transitions on the button's `aria-expanded`:

| Part | Opening | Closing |
|---|---|---|
| Surface (`::before`) | `translateY(-100%)` to none over `--pop-in` (200 ms) on `--ease-out`, so the paper is always ahead of the links | back over `--pop-out` (160 ms) on `--ease-in-out`: it starts slowly, so the links, fading together, are gone before the paper passes them |
| Links (`opacity`, `translate` 6 px) | the first with the surface, the rest `--stagger-row` (30 ms) apart, each over `--press-dur` (120 ms): no blank panel, and no link over the page where the paper has not reached (a per-frame test holds both); the first whole at about 85 ms, all at rest by about 250 ms | together, over `--press-dur` |
| Line (`::after`, `opacity`) | fades in over `--stagger-row` once the surface is down (after `--pop-in`), so it is never above the paper's edge on a capped menu | gone at once |

A closed menu is `display: none` (not focusable, not read); `@starting-style` gives its first opening the closed pose, and a
browser without it just shows the menu. Transitions retarget from the pose they are in, so a press mid-way goes on from there
(`tools/test_site.mjs` presses twice, 80 ms apart). `transition.js` writes "Close" or "Menu" on the button (the button's
`min-width` keeps both the same width), and on closing keeps `data-closing` and `inert` until the exit's transitions have
finished (a timer only if they never do). Under reduced motion there is no pose and no transition: the menu is there at once.
Rows are one link each, 48 px, full width, body size, 600; the current page's line is a 2 px wine underline under its word.
On a short screen (a phone on its side, text at 200%) the nav is capped to the room under the bar (`--under`, written by
`transition.js` as it opens, with `100dvh` and a `100vh` fallback) and scrolls inside itself (`overflow: hidden auto`,
`overscroll-behavior: contain`, so neither it nor its end moves the page or closes the menu). Its paper is a grid item over
every row, so it scrolls with the links. The 1 px ink line at the foot is a second grid item (`::after`), `position: sticky; bottom: 0`, so the
menu's visible bottom edge has it at every scroll position, shown only while the paper is at rest. `--under` is the
bar's exact bottom, unrounded, so a capped menu ends at the screen's edge with no page pixel under it.
`hidden`, not `clip`, so an iOS before 16 never draws the sliding surface over the Menu button.

**The laptop's mark** (`min-width: 761px`): `transition.js` adds one `span.nav-mark` (`aria-hidden`) to the nav, a wine line 2 px tall,
undrawn (`visibility: hidden`) until it is posed, so no speck shows at the nav's corner while the first load settles,
posed like the tab mark by `translate(x, y) scaleX(width)` where the current link's own border is. When it is placed the nav
gets `data-marked` and that link's own border is switched off. It waits for the fonts and the first load's entrance (the
link keeps its border until then). A page change moves `aria-current` at the swap (`morph`, which skips the mark and keeps
`data-marked`, `data-closing` and `inert`, so the menu's exit survives the swap and the close waits only on its own transitions). It starts at the press, not when the page lands: `go()` says `ah:going` with the destination's URL (a click, Back,
Forward, or a change dropped for the page already shown), the bar link for that page, or none, is the target, and the swap
(a `MutationObserver` on `aria-current`) only corrects the end if it differs. It slides from the old link's pose to the new one's over `--slide-dur`
on `--ease-in-out`, 12% wider (`--stretch`) at the half way, as the tab mark does. From a page with no current link (terms,
cases, code signing, thanks) it draws in from the new link's left edge by `scaleX`; to one, it fades out over `--pop-out`. A
resize or the fonts arriving re-place it at once; under reduced motion it jumps; at 760 px and below there is none.

## The loading screen (AH-300)

John, 2026-12-04: "give the entire thing a loading screen so it looks like it's loading data, not just the sample chart."
The first page of a visit opens behind a paper screen. Since AH-318 (John, 2026-12-05: "a loading skeleton that matches the
dimensions and designs of our website") that screen is the page's own first screen as still bars: a shadow copy of the notice line, the
header and the first two sections, laid out by `styles.css` linked inside it, so its notice line, logo, menu, headline, first paragraph, buttons and sample top bar sit within 2 px of the real ones
(`tools/test_site.mjs`). Nothing in the copy moves. `boot.js` builds it before the first paint, on every page that loads it, unless the visitor came from a page of this site
(`document.referrer` starts with `location.origin`), so only a fresh arrival or a reload from elsewhere sees it. Nothing is
stored: privacy.html promises no cookie, no local storage and no session storage, and a static check keeps every script
of the site off them. It is held 600 ms at the soonest (once the page has
loaded) and lifted by 1200 ms whether the page has loaded or not, then fades over `--land-fade`. It is `aria-hidden`, takes
no focus, and never exists under reduced motion, with no script or in print. The older checks of `tools/test_site.mjs` arrive
with a same-site referrer (`open()`), so only the AH-300 checks ask for the screen.

## AH-285 (2026-12-03): the add-in's folds

The website's menu now grows out of the header bar and its links arrive 30 ms apart; the add-in has no menu, its drawers
are the folds (`details.more`, Options and the card's Ask AI), so they get the same language (`frontend/components/motion.js`
`initFolds`, `frontend/styles/components.css`).

- **Opening.** A press on a summary (pointer, Enter or Space all click it) lays the fold's content out at once; height does
  not move in the pane, so only its direct children arrive: each fades from opacity 0 and rises from 6 px, 180 ms on the
  pane's `--ease`, the 1st, 2nd, 3rd and 4th lines start at 0, 30, 60 and 90 ms, and the 5th and any after it start at 90 ms with the 4th,
  so all are at rest by 270 ms.
- **The plus.** `summary::after` is the bar, `summary::before` the upright; opening takes the upright from `scaleY(1)` to 0
  over the same 180 ms and closing gives it back. A press while it moves turns it round from where it is when it is heading away from the pose the press needs, and leaves it
  running when it is heading there already (a script can shut or open a fold mid-move). The stylesheet holds
  the end pose (`details[open] > summary::before`, so nested folds keep their own sign), so the animation is cancelled when it ends.
- **Closing.** Instant, the lines gone in the frame of the press. Holding them for a leaving animation takes
  `content-visibility` in a transition (with `::details-content` and `allow-discrete`), which is neither a transform nor an
  opacity and which the static test in `frontend/selfcheck.js` (transition lists) refuses.
- **Only a person's press moves.** The movement starts from a click on the summary. A fold the pane opens or closes itself
  (Ask AI on a card with no fix, any `.open = true`) shows its final state at once, as does every fold under reduced motion
  (`document.getAnimations()` is empty).
- **Why script, not CSS.** A transition or a keyframe animation on the lines did not start again on a second opening in
  Chromium 158: a closed fold's lines are not restyled, so their style is the old rest style and nothing changes.

