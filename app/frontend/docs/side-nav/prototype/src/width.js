function watchExpandedWidth(root, items) {
  function fitWidth() {
    const css = getComputedStyle(root);
    const px = (name, fallback) => parseFloat(css.getPropertyValue(`--rp-side-nav-${name}`)) || fallback;

    // 用导航文字的实际字体和字重测量, 不受收起状态或省略号影响.
    const probe = document.createElement("span");
    probe.className = "side-nav__probe";
    root.append(probe);
    let widest = 0;
    for (const { label } of items) {
      probe.textContent = label;
      widest = Math.max(widest, probe.getBoundingClientRect().width);
    }
    probe.remove();

    const padding = 2 * px("padding", 12) + px("item-start", 10) + px("item-end", 14);
    const iconSpace = items.some((item) => item.icon) ? px("icon-size", 20) + px("item-gap", 12) : 0;
    const ideal = Math.ceil(widest + padding + iconSpace);
    const width = Math.min(px("max-width", 240), Math.max(px("min-width", 120), ideal));
    root.style.setProperty("--rp-side-nav-width", `${width}px`);
  }

  fitWidth();
  document.fonts?.ready.then(fitWidth);
  addEventListener("resize", fitWidth);
}
