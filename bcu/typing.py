"""Send key combinations using the current X11 keyboard layout."""
from contextlib import ExitStack, contextmanager
import time

from Xlib import XK

from bcu.keys import parse_combo

KEY_SECONDS = 0.03
TYPE_SECONDS = 0.012
TYPE_BATCH_SIZE = 8
TYPE_CONTROL_KEYS = (XK.XK_Return, XK.XK_Tab)
KEYMAP_SETTLE_SECONDS = 0.10


@contextmanager
def held_keys(x11, codes):
    with ExitStack() as stack:
        for code in codes:
            x11.key(code, True)
            stack.callback(x11.key, code, False)
        yield


@contextmanager
def held_modifiers(x11, modifiers):
    keysyms = [k for name in dict.fromkeys(modifiers) for k in parse_combo(name)]
    codes = [x11.plan(k)[0] for k in keysyms]
    with held_keys(x11, codes):
        if codes:
            time.sleep(KEY_SECONDS)
        yield


def press_keysyms(x11, keysyms, hold, pause, guarded_sleep):
    plans = [x11.plan(keysym) for keysym in keysyms]
    missing = [index for index, plan in enumerate(plans) if plan is None]
    if len(missing) > 1:
        raise ValueError("At most one key in a combo can be missing from the keyboard layout.")
    with ExitStack() as stack:
        if missing:
            index = missing[0]
            spare = stack.enter_context(x11.temporary_keysym(keysyms[index]))
            plans[index] = (spare, False)
        codes = [code for code, _ in plans]
        if any(shift for _, shift in plans) and x11.shift_keycode not in codes:
            codes.insert(0, x11.shift_keycode)
        guarded_sleep(0)
        with held_keys(x11, codes):
            guarded_sleep(max(pause, hold))
        time.sleep(pause)
        if missing:
            # Keep the temporary mapping alive while Blender drains its input queue.
            guarded_sleep(KEYMAP_SETTLE_SECONDS)


def type_keysyms(x11, keysyms: list[int], pointer) -> None:
    if len(keysyms) < TYPE_BATCH_SIZE:
        for keysym in keysyms:
            press_keysyms(x11, [keysym], 0.0, TYPE_SECONDS, pointer.pause)
        return

    batch = []
    for keysym in keysyms:
        plan = x11.plan(keysym)
        if plan is None or keysym in TYPE_CONTROL_KEYS:
            if batch:
                _send_typing_batch(x11, batch, pointer)
                batch.clear()
            # Let Blender process field changes and temporary keymap changes in order.
            press_keysyms(x11, [keysym], 0.0, TYPE_SECONDS, pointer.pause)
        else:
            batch.append(plan)
            if len(batch) == TYPE_BATCH_SIZE:
                _send_typing_batch(x11, batch, pointer)
                batch.clear()
    if batch:
        _send_typing_batch(x11, batch, pointer)


def _send_typing_batch(x11, plans, pointer) -> None:
    events = []
    for code, shift in plans:
        if shift:
            events.append((x11.shift_keycode, True, 0))
        # Separate event timestamps so repeated keys do not look like autorepeat.
        events.extend(((code, True, 1), (code, False, 1)))
        if shift:
            events.append((x11.shift_keycode, False, 0))
    pointer.check()
    x11.key_batch(events)
    pointer.check()
