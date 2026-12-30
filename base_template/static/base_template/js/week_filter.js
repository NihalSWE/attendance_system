/* Month, Year, Week in one go (2026-12-30): changing the month or year refills
   the week list at once, so Show is pressed only once. The rules are those of
   common/weeks.py: every week with a day in the month, the running one marked. */
(function () {
    const NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const DAY = 24 * 60 * 60 * 1000;

    // Dates as UTC midnights: no clock change can move one.
    function iso(time) { return new Date(time).toISOString().slice(0, 10); }
    function short(time) {
        const day = new Date(time);
        return String(day.getUTCDate()).padStart(2, "0") + " " + NAMES[day.getUTCMonth()];
    }

    function weeksOf(year, month, startsOn) {
        const begin = Date.UTC(year, month - 1, 1);
        const end = Date.UTC(year, month, 0);
        const weekday = (new Date(begin).getUTCDay() + 6) % 7;      // Monday is 0, as in Python
        const weeks = [];
        for (let first = begin - ((weekday - startsOn + 7) % 7) * DAY; first <= end; first += 7 * DAY) {
            weeks.push([first, first + 6 * DAY]);
        }
        return weeks;
    }

    document.querySelectorAll("select[data-week-filter]").forEach(function (list) {
        const month = list.form.elements.month;
        const year = list.form.elements.year;
        if (!month || !year) return;

        function refill() {
            const today = list.dataset.today;
            const before = list.value;
            const weeks = weeksOf(Number(year.value), Number(month.value), Number(list.dataset.weekFilter));
            let chosen = iso(weeks[0][0]);
            weeks.forEach(function ([first]) { if (iso(first) <= today) chosen = iso(first); });
            if (weeks.some(function ([first]) { return iso(first) === before; })) chosen = before;
            list.replaceChildren(...weeks.map(function ([first, last]) {
                const running = iso(first) <= today && today <= iso(last);
                return new Option(short(first) + " – " + short(last) + (running ? " (this week)" : ""), iso(first));
            }));
            list.value = chosen;
            list.dispatchEvent(new Event("change", {bubbles: true}));    // the drawn select follows
        }

        month.addEventListener("change", refill);
        year.addEventListener("change", refill);
    });
})();
