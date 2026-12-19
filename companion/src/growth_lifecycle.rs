//! Growth companion dispatch. Keep down notifications before native cleanup
//! and flush captured settlements only after the original death handler.
use crate::native_actor::{incapacitated, stats};
use crate::{is_local, spirit_runtime, ACTIVE, BASE, DEATH_ORIG};
use std::sync::atomic::Ordering;

pub(crate) unsafe extern "system" fn death_detour(actor: usize) {
    let original: unsafe extern "system" fn(usize) =
        std::mem::transmute(DEATH_ORIG.load(Ordering::Acquire));
    let base = BASE.load(Ordering::Acquire);
    if ACTIVE.load(Ordering::Acquire) {
        if is_local(actor, base) {
            spirit_runtime::notify(actor, crate::balloon::DOWN, base);
            crate::ultimate_challenge::clear(actor, base);
        }
        spirit_runtime::observe_soul(actor, base, false);
    }
    original(actor);
    if ACTIVE.load(Ordering::Acquire) {
        spirit_runtime::flush_capture(base);
    }
}

pub(crate) unsafe fn on_effect(player: usize, effect: i32, base: usize) {
    if stats(player) != 0 {
        spirit_runtime::notify(player, effect, base);
    }
}

pub(crate) unsafe fn update(player: usize, base: usize, dt: f32) {
    crate::essence_reaver::update(player, base);
    let stats = stats(player);
    if stats != 0 {
        spirit_runtime::update(player, base, incapacitated(player, stats), dt);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    static CALLS: AtomicUsize = AtomicUsize::new(0);
    static ACTOR: AtomicUsize = AtomicUsize::new(0);

    unsafe extern "system" fn record(actor: usize) {
        ACTOR.store(actor, Ordering::Relaxed);
        CALLS.fetch_add(1, Ordering::Relaxed);
    }

    #[test]
    fn inactive_dispatch_still_forwards_death_once() {
        CALLS.store(0, Ordering::Relaxed);
        let prior = ACTIVE.swap(false, Ordering::AcqRel);
        let original = DEATH_ORIG.swap(record as *mut u8, Ordering::AcqRel);
        unsafe { death_detour(123) };
        DEATH_ORIG.store(original, Ordering::Release);
        ACTIVE.store(prior, Ordering::Release);
        assert_eq!(CALLS.load(Ordering::Relaxed), 1);
        assert_eq!(ACTOR.load(Ordering::Relaxed), 123);
    }
}
