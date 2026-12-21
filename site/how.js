// Inside Arcas (how.html, AH-491): the page opens with a game, a ledger with one wrong balance. With no script the page
// simply shows the answer and its maths (styles.css hides them only under html[data-js]); here a tap on the wrong cell, or
// Show me, brings them in, and any other cell says to look again. It wires the page it finds, and again each time
// transition.js swaps one in ("ah:page").
(() => {
  const mount = (root) => {
    const game = root.querySelector(".how-game");
    if (!game || game.hasAttribute("data-ready")) return;
    game.setAttribute("data-ready", "");
    const right = game.querySelector("[data-wrong]");
    const solve = () => { game.setAttribute("data-state", "solved"); right.focus(); };
    for (const cell of game.querySelectorAll(".how-cell")) {
      cell.addEventListener("click", () => {
        if (game.getAttribute("data-state") === "solved") return;
        if (cell === right) solve(); else game.setAttribute("data-state", "nope");
      });
    }
    game.querySelector(".how-show").addEventListener("click", solve);
  };
  document.addEventListener("ah:page", (e) => mount((e.detail && e.detail.root) || document));
  mount(document);
})();
