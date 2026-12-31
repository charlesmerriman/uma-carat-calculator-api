/**
 * The Django admin's "Choose a time" list, with the times the game's schedule
 * uses (UTC) in place of Midnight, 6 a.m., Noon and 6 p.m. The "Now" link
 * beside each box is Django's own and stays.
 *
 * Django's list holds whole hours, so 21:59:59 needs its handler too: a time
 * written as text goes into the box as it is.
 *
 * Runs at DOMContentLoaded: after Django's DateTimeShortcuts.js is there
 * whatever the script order, and before the "load" event that draws the lists.
 */
document.addEventListener("DOMContentLoaded", () => {
    const shortcuts = window.DateTimeShortcuts;
    if (!shortcuts) return; // a page with no date or time box

    shortcuts.clockHours.default_ = ["22:00:00", "21:59:59", "15:00:00", "14:59:59"].map((time) => [time, time]);

    const whole = shortcuts.handleClockQuicklink;
    shortcuts.handleClockQuicklink = (num, value) => {
        if (typeof value !== "string") return whole(num, value); // "Now"
        const input = shortcuts.clockInputs[num];
        input.value = value;
        input.focus();
        shortcuts.dismissClock(num);
    };
});
