/**
 * "Fill in the Global link" under an empty Global source: umapyoi.net numbers an
 * article alike on both servers (/news/936 and /en/news/936), so the JP source
 * gives the Global one. Global may not have announced it yet, or not under that
 * number, so once filled in it is a link to look at before saving.
 *
 * The site's own editor has the same button (SourceLinks.tsx, GlobalLinkFill).
 */
document.addEventListener("DOMContentLoaded", () => {
    const jp = document.getElementById("id_jp_link");
    const global = document.getElementById("id_global_link");
    if (!jp || !global) return; // a page with no sources

    const button = Object.assign(document.createElement("a"), { className: "text-link", hidden: true });
    button.setAttribute("role", "button");
    button.style.cssText = "display: inline-block; margin-top: 0.5rem; cursor: pointer; font-weight: 600;";
    global.insertAdjacentElement("afterend", button);

    const draw = () => {
        const article = /^https?:\/\/(?:www\.)?umapyoi\.net\/news\/(\d+)\/?(?:\?lang=\w+)?$/i.exec(jp.value.trim());
        const url = article && `https://umapyoi.net/en/news/${article[1]}`;
        const filled = global.value.trim();
        button.hidden = !url || (filled !== "" && filled !== url);
        button.style.display = button.hidden ? "none" : "inline-block";
        button.textContent = filled ? "Open the Global link" : "Fill in the Global link";
        button.target = filled ? "_blank" : "";
        button.rel = "noopener noreferrer";
        button.href = url || "#";
    };
    button.addEventListener("click", (event) => {
        if (global.value.trim()) return; // "Open": a plain link
        event.preventDefault();
        global.value = button.href;
        draw();
    });
    jp.addEventListener("input", draw);
    global.addEventListener("input", draw);
    draw();
});
