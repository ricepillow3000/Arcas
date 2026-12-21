(() => {
  const ASK = "Tap the balance that looks wrong.";
  const NOPE = "Not that one. Look at the balances.";
  const mount = (root) => {
    const game = root.querySelector(".how-game");
    if (!game || game.hasAttribute("data-ready")) return;
    game.setAttribute("data-ready", "");
    const say = game.querySelector(".how-say");
    const answer = say.textContent.replace(/^[^.]*\.\s*/, "");
    let right;
    for (const span of game.querySelectorAll("span.how-cell")) {
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = span.className;
      cell.textContent = span.textContent;
      cell.setAttribute("aria-label", `Balance ${span.textContent} on ${span.getAttribute("data-day")}`);
      if (span.hasAttribute("data-wrong")) { cell.setAttribute("data-wrong", ""); right = cell; }
      span.replaceWith(cell);
      cell.addEventListener("click", () => {
        if (game.getAttribute("data-state") === "solved") return;
        if (cell === right) solve(); else { game.setAttribute("data-state", "nope"); say.textContent = NOPE; }
      });
    }
    const solve = () => { game.setAttribute("data-state", "solved"); say.textContent = answer; right.focus(); };
    say.textContent = ASK;
    game.querySelector(".how-show").addEventListener("click", solve);
  };
  document.addEventListener("ah:page", (e) => mount((e.detail && e.detail.root) || document));
  mount(document);
})();
