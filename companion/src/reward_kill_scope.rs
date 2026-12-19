//! A kill settlement can be wrapped by both mods. The growth listener asks
//! only while the original game settlement is executing on this thread.
use std::cell::Cell;
thread_local! { static CURRENT: Cell<(usize, u32)> = const { Cell::new((0, 0)) }; }

pub(crate) fn during<T>(recipient: usize, victim: usize, received: bool, settle: impl FnOnce()->T) -> T {
    struct Restore<'a>(&'a Cell<(usize, u32)>, (usize, u32));
    impl Drop for Restore<'_> { fn drop(&mut self) { self.0.set(self.1); } }
    CURRENT.with(|current| {
        let route = if victim != 0 { 3 } else if received { 4 } else { 0 };
        let _restore = Restore(current, current.replace((recipient, route)));
        let _sample = crate::settlement_trace::enter(route);
        settle()
    })
}

#[no_mangle]
pub extern "system" fn NightembersGrowthKillRoute(actor: usize) -> u32 {
    let (recipient, route) = CURRENT.with(Cell::get);
    let answer = if actor != 0 && actor == recipient { route } else { 0 };
    crate::settlement_trace::query(answer);
    answer
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn kill_route_requires_the_matching_actor_inside_settlement() {
        during(17, 80, false, || {
            assert_eq!(NightembersGrowthKillRoute(17), 3);
            assert_eq!(NightembersGrowthKillRoute(18), 0);
            during(17, 0, true, || assert_eq!(NightembersGrowthKillRoute(17), 4));
            during(17, 0, false, || assert_eq!(NightembersGrowthKillRoute(17), 0));
            assert_eq!(NightembersGrowthKillRoute(17), 3);
        });
        assert_eq!(NightembersGrowthKillRoute(17), 0);
    }
}
