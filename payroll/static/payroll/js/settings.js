/* Overtime settings and Salary settings (2026-12-30).

   1. Salary settings shows one section at a time: the address (#penalty-rules)
      says which, so links, Back and a reload land on the same one. A link to
      something inside a section (#bonus-departments) opens that section.
   2. "Start from" says in words which salary the chosen month first reaches
      (worked out by the server, payroll.views._starts_words).
   3. The short-overtime boxes show what a few times would pay, the way
      policy.SalaryRules.payable_overtime counts them.
*/
document.addEventListener("DOMContentLoaded", function () {
    "use strict";

    const panels = Array.from(document.querySelectorAll(".set-panel"));
    function open(id, atStart) {
        const target = id && document.getElementById(id);
        const panel = target && target.closest(".set-panel");
        if (!panel) return false;
        panels.forEach(each => each.classList.toggle("is-open", each === panel));
        document.querySelectorAll(".set-nav [href^='#']").forEach(function (link) {
            if (link.hash === "#" + panel.id) {
                link.setAttribute("aria-current", "true");
                // On a phone the sections are one row that scrolls sideways.
                const row = link.parentElement;
                row.scrollLeft = link.offsetLeft - (row.clientWidth - link.offsetWidth) / 2;
            }
            else link.removeAttribute("aria-current");
        });
        // A table drawn while hidden has no widths yet.
        window.dispatchEvent(new Event("resize"));
        if (target !== panel) target.scrollIntoView({block: "start"});
        else if (atStart || panel.getBoundingClientRect().top < 0) window.scrollTo(0, 0);
        return true;
    }
    if (panels.length) {
        const moved = {"#overtime-rules": 1, "#hours-added-up": 1};
        const away = document.querySelector("[data-overtime-settings]");
        if (moved[location.hash] && away) location.replace(away.href);
        // A refused form keeps its own section open, whatever the address says.
        const nav = document.querySelector("[data-open-section]");
        if (nav.dataset.openSection !== "overview" || !open(location.hash.slice(1), true)) {
            open(nav.dataset.openSection, true);
        }
        // The browser jumps to the address's section once the page has loaded:
        // for a whole section, show the page from its title instead.
        window.addEventListener("load", function () {
            const target = document.getElementById(location.hash.slice(1));
            if (target && panels.includes(target)) requestAnimationFrame(() => window.scrollTo(0, 0));
        });
        window.addEventListener("hashchange", () => open(location.hash.slice(1), true));
    }

    const starts = document.getElementById("rules-starts");
    if (starts) {
        const words = JSON.parse(starts.textContent);
        document.querySelectorAll("[data-rules-start]").forEach(function (box) {
            const month = box.querySelector("[name=applies_month]");
            const year = box.querySelector("[name=applies_year]");
            const say = function () {
                const text = words[year.value + "-" + month.value];
                if (text) box.querySelector("[data-starts-text]").textContent = text;
            };
            [month, year].forEach(select => select.addEventListener("change", say));
            say();
        });
    }

    const tries = document.querySelector("[data-overtime-try]");
    if (tries) {
        const least = document.querySelector("[name=minimum_overtime_minutes]");
        const block = document.querySelector("[name=overtime_rounding_minutes]");
        const show = function () {
            const minimum = Number(least.value) || 0;
            const step = Number(block.value) || 0;
            tries.querySelectorAll("[data-minutes]").forEach(function (cell) {
                let minutes = Number(cell.dataset.minutes);
                if (minutes < minimum) minutes = 0;
                else if (step) {
                    const extra = minimum && minutes % step >= minimum ? 1 : 0;
                    minutes = (Math.floor(minutes / step) + extra) * step;
                }
                const parts = [];
                if (minutes >= 60) parts.push(Math.floor(minutes / 60) + " h");
                if (minutes % 60) parts.push(minutes % 60 + " min");
                cell.textContent = parts.join(" ") || "nothing";
            });
        };
        [least, block].forEach(function (box) {
            box.addEventListener("input", show);
            box.addEventListener("change", show);
        });
        show();
        tries.hidden = false;
    }
});
