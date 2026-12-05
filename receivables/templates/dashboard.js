(() => {
  const scenes = Array.from(document.querySelectorAll("[data-view]"));
  const tabs = Array.from(document.querySelectorAll("[data-view-link]"));
  if (!scenes.length) return;

  function show(view) {
    for (const scene of scenes) scene.hidden = scene.id !== view;
    for (const tab of tabs) {
      if (tab.getAttribute("href") === "#" + view) {
        tab.setAttribute("aria-current", "page");
      } else {
        tab.removeAttribute("aria-current");
      }
    }
  }

  function readHash() {
    const id = location.hash.slice(1);
    const target = document.getElementById(id);
    const scene = target && target.closest("[data-view]");
    if (scene) show(scene.id);
    else if (!id) show("overview");
  }

  show("overview");
  readHash();
  window.addEventListener("hashchange", readHash);
})();
