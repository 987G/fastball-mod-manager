/* SETTINGS > OFFLINE EXTRAS, the parts that need no page: the choices with their sentences, which of them is shown as
 * chosen (state.extras, app/extras.py), and the words of the notes and the question. A choice is {equipment,
 * diamond_dynasty, moved}; `moved`: Diamond Dynasty took the equipment off "As the game has it", so turning it off again
 * puts that back. app.js draws them; tests/test_extrasview_js.py runs these under Node. */
(function () {
  const CHOICES = {
    equipment: [
      ["game", "As the game has it", "You have only the items the game itself gives you."],
      ["owned", "Everything unlocked", "Every bat, glove and other item is yours in every Road to the Show save."],
      ["packs", "Earn it from packs", "The items start locked, and you get them from packs you earn by playing."],
    ],
    diamond_dynasty: [
      [false, "Off", "Diamond Dynasty stays closed, as in any game without a connection."],
      [true, "On", "You can play Diamond Dynasty without a connection, with a team that is kept on this PC."],
    ],
  };
  const NOT_GAME = "Not possible with Diamond Dynasty on, which needs the added equipment.";
  const SAVES = "in every Road to the Show save";
  const nameOf = (equipment) => CHOICES.equipment.find(([value]) => value === equipment)[1];

  /** What the player has now. Items that the next PLAY unlocks count as unlocked; note() says that they are not yet. */
  const present = (e) => ({ equipment: e.unlocks_at_play ? "owned" : e.equipment, diamond_dynasty: e.diamond_dynasty });

  /** Something is left of the added equipment or its packs, and this choice takes it out. */
  const finishes = (e, want) => !!e.unfinished && want.equipment === "game" && !want.diamond_dynasty;

  const differs = (e, want) => {
    const now = present(e);
    return finishes(e, want) || want.equipment !== now.equipment || want.diamond_dynasty !== now.diamond_dynasty;
  };

  /** `want` after a press on one choice. */
  function pick(want, part, value) {
    if (part === "equipment") return { equipment: value, diamond_dynasty: want.diamond_dynasty, moved: false };
    if (value && want.equipment === "game") return { equipment: "packs", diamond_dynasty: true, moved: true };
    if (!value && want.moved) return { equipment: "game", diamond_dynasty: false, moved: false };
    return { equipment: want.equipment, diamond_dynasty: value, moved: !!want.moved };
  }

  /** The line beside CHANGE. `status` is the session's. */
  function note(e, want, status) {
    const said = [];
    if (want.moved) said.push(`Diamond Dynasty needs the added equipment, so the equipment is now on ${nameOf("packs")}.`);
    if (e.unlocks_at_play) said.push(`The equipment is not unlocked in the game yet${e.cannot ? "" : "; your next PLAY unlocks it"}.`);
    else if (finishes(e, want)) {
      said.push("Parts of the added equipment or its packs are still in the game.");
      if (!e.cannot && (status === "idle" || status === "error")) said.push("CHANGE takes them out.");
    } else if (e.unfinished && e.diamond_dynasty && !differs(e, want)) {
      said.push("Diamond Dynasty is on, but the equipment it needs is not in the game.");
      if (!e.cannot) said.push("Choose what you want, then press CHANGE.");
    }
    if (differs(e, want)) {
      if (status === "running") said.push("Close the game first; then you can change this.");
      else if (status !== "idle" && status !== "error") said.push("You can change this as soon as the manager is done with what it is doing.");
    }
    return said.join(" ");
  }

  /** What went wrong with the last change, and what has to be put right first; the same reason only once. */
  function warn(e) {
    const failed = e.failed || "", cannot = e.cannot && !failed.includes(e.cannot) ? e.cannot : "";
    return [failed, cannot].filter(Boolean).join(" ");
  }

  /** The question before CHANGE, as paragraphs: what happens to the equipment, to Diamond Dynasty, and what to do first. */
  function question(e, want) {
    const from = e.equipment, to = want.equipment, dd = want.diamond_dynasty;
    const last = "Close the game and Fastball's window first.";
    const again = "What your packs gave you comes back when you turn them on again.";
    if (finishes(e, want) && !e.diamond_dynasty) {
      return [`This takes what is left of the added equipment and its packs out of every Road to the Show save: you have only `
        + `the items the game itself gives you. ${again}`, last];
    }
    if (from === to && dd === e.diamond_dynasty) {   // only the next PLAY was going to change it
      return [`The equipment stays ${to === "game" ? "as the game has it" : "locked"} ${SAVES}: the next PLAY no longer `
        + "unlocks it. Nothing else changes."];
    }
    const kept = "What your packs gave you before is kept.";
    const equipment = {
      owned: from === "owned" ? "Your equipment stays unlocked."
        : `This unlocks every equipment item ${SAVES}.` + (from === "game" ? " The first time, that takes a few minutes." : ""),
      packs: from === "packs" && e.unlocks_at_play ? `The equipment stays locked ${SAVES}: the next PLAY no longer unlocks it.`
        : from === "packs" ? "You go on earning your equipment from packs."
        : from === "owned" ? `This locks the equipment ${SAVES}, and you get the items from packs you earn by playing. ${kept}`
          : `This adds the equipment, locked, ${SAVES}, and you get the items from packs you earn by playing. The first time, `
            + "that takes a few minutes.",
      game: from === "owned" ? `This locks the equipment ${SAVES} again: you have only the items the game itself gives you.`
        : "This takes the added equipment and its packs out of every Road to the Show save: you have only the items the "
          + `game itself gives you. ${again}`,
    }[to];
    const dynasty = dd === e.diamond_dynasty ? ""
      : dd ? "This turns Diamond Dynasty offline on. The first time, it downloads the cards and their pictures: about 1 GB, "
        + "which takes about 40 minutes. You can stop it and go on later."
        : "This turns Diamond Dynasty offline off. Your team and the downloads are kept.";
    return [equipment, dynasty, last].filter(Boolean);
  }

  window.ExtrasView = { CHOICES, NOT_GAME, present, differs, pick, note, warn, question };
})();
