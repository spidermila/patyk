// Shared by the dialogs (PlanDialog, RuleDetails): which element opened them, and Tab containment.
const INSIDE = '.plan-dialog, .details-drawer'; // string: selector of the modals
const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]:not([tabindex="-1"])'; // string
const RETRY_MS = 50; // number: wait between focus attempts on a disabled opener
const RETRIES = 20; // number: attempts before giving up (1 s)

// A trigger is disabled while its preview loads, which drops the focus to <body>, so document.activeElement
// at mount time is useless. Safari and Firefox on macOS do not focus a button on click, so a click is recorded too.
// ponytail: one pair of listeners for the page's lifetime, per-trigger bookkeeping in each parent if that ever matters.
let lastOutside = null; // Element | null: the last element focused or clicked outside any dialog
document.addEventListener('focusin', event => {
  if (!event.target.closest(INSIDE)) lastOutside = event.target;
});
document.addEventListener('click', event => {
  const trigger = event.target.closest('button, a[href]');
  if (trigger && !trigger.closest(INSIDE)) lastOutside = trigger;
}, true);

export function lastOpener() {
  return lastOutside;
}

// After a successful Confirm the trigger is still disabled (busy) when the dialog unmounts: wait until it is enabled again.
// A retry must not steal focus: PlanDialog is re-keyed while its opener is busy, so the old instance's retry would
// otherwise focus the opener behind the new dialog. Retries give up once a dialog is open or the user moved focus.
export function restoreFocus(element, tries = RETRIES) {
  if (!element || !element.isConnected) return;
  // the first call runs in beforeUnmount, while the closing dialog is still in the DOM
  if (tries < RETRIES && (document.querySelector(INSIDE) || document.activeElement !== document.body)) return;
  if (!element.disabled) element.focus();
  else if (tries > 0) setTimeout(() => restoreFocus(element, tries - 1), RETRY_MS);
}

// aria-modal does not stop Tab from reaching the page behind the overlay
export function keepFocusInside(event, box) {
  const stops = [...box.querySelectorAll(FOCUSABLE)].filter(el => !el.disabled);
  if (!stops.length) {
    event.preventDefault();
    return;
  }
  const edge = event.shiftKey ? stops[0] : stops[stops.length - 1];
  if (document.activeElement === edge || !box.contains(document.activeElement) || (event.shiftKey && document.activeElement === box)) {
    event.preventDefault();
    (event.shiftKey ? stops[stops.length - 1] : stops[0]).focus();
  }
}
