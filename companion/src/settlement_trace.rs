// Test-only. No actor pointers, rewards, writes or growth decisions.
use std::cell::Cell;
use std::sync::atomic::{AtomicU64, Ordering};
static NEXT: AtomicU64 = AtomicU64::new(1);
static LOST: AtomicU64 = AtomicU64::new(0);
static BUS: std::sync::OnceLock<std::sync::mpsc::SyncSender<(Sample,u64)>> = std::sync::OnceLock::new();
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct Sample { seq:u64, begin:u64, route:u32, calls:u32, matched:u32 }
thread_local! { static CURRENT: Cell<Option<Sample>> = const { Cell::new(None) }; }
pub(crate) fn start() {
    use std::sync::mpsc::{sync_channel,RecvTimeoutError};
    if std::env::var("NIGHTEMBERS_SETTLEMENT_TRACE").as_deref() != Ok("1") {
        return;
    }
    let (tx,rx)=sync_channel::<(Sample,u64)>(512);
    let pid=std::process::id();
    let worker=std::thread::Builder::new().name("NE-test-trace".into()).spawn(move||{
        let mut last=0;
        loop {
            let now=unsafe {crate::GetTickCount64()};
            if last==0 || now.saturating_sub(last)>=10000 {
                crate::nlog_info!("NE_scope_alive pid={} ms={} lost={}",pid,now,LOST.load(Ordering::Relaxed));
                last=now;
            }
            match rx.recv_timeout(std::time::Duration::from_secs(10)) {
                Ok((s,end))=>crate::nlog_info!("NE_scope pid={} seq={} ms={} end={} route={} calls={} matched={}",
                    pid,s.seq,s.begin,end,s.route,s.calls,s.matched),
                Err(RecvTimeoutError::Timeout)=>continue,
                Err(RecvTimeoutError::Disconnected)=>break,
            }
        }
    });
    if worker.is_ok() && BUS.set(tx).is_ok() {
        crate::nlog_info!("NE_scope_start pid={} ms={}",pid,unsafe {crate::GetTickCount64()});
    } else { crate::nlog_info!("NE_scope_unavailable pid={}",pid); }
}
pub(crate) struct Guard(Option<Sample>);
pub(crate) fn enter(route:u32) -> Guard {
    if !cfg!(test) && BUS.get().is_none() { return Guard(None); }
    let s=Sample { seq:NEXT.fetch_add(1, Ordering::Relaxed), begin:unsafe {crate::GetTickCount64()}, route, ..Default::default() };
    Guard(CURRENT.with(|c| c.replace(Some(s))))
}
pub(crate) fn query(answer:u32) {
    if !cfg!(test) && BUS.get().is_none() { return; }
    CURRENT.with(|c| if let Some(mut s)=c.get(){
        s.calls=s.calls.saturating_add(1);
        if answer!=0 && answer==s.route { s.matched=s.matched.saturating_add(1); }
        c.set(Some(s));
    });
}
impl Drop for Guard {
    fn drop(&mut self) {
        if !cfg!(test) && BUS.get().is_none() { return; }
        if let Some(s)=CURRENT.with(|c| c.replace(self.0)) {
            if let Some(bus)=BUS.get() {
                if bus.try_send((s,unsafe {crate::GetTickCount64()})).is_err() {
                    LOST.fetch_add(1,Ordering::Relaxed);
                }
            }
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::reward_kill_scope::{during,NightembersGrowthKillRoute as read};
    fn stats()->(u32,u32,u32){let s=CURRENT.with(Cell::get).unwrap();(s.route,s.calls,s.matched)}
    #[test]
    fn same_tick_burst_keeps_distinct_scopes() {
        let mut ids=Vec::new();
        for _ in 0..3 {
            during(8,10,false,||{
                ids.push(CURRENT.with(Cell::get).unwrap().seq);
                assert_eq!(read(8),3);
                assert_eq!(stats(),(3,1,1));
            });
        }
        assert!(ids.windows(2).all(|w|w[0]<w[1]));
    }
    #[test]
    fn nested_and_mismatched() {
        let result=during(8,10,false,||{
            assert_eq!(read(9),0);
            during(9,0,true,||{assert_eq!(read(9),4);assert_eq!(stats(),(4,1,1));});
            assert_eq!(stats(),(3,1,0));
            assert_eq!(read(8),3);
            assert_eq!(stats(),(3,2,1)); 77
        });
        assert_eq!(result,77);
        assert!(CURRENT.with(Cell::get).is_none());
    }
    #[test]
    fn no_query_and_no_receipt() {
        during(2,10,false,||assert_eq!(stats(),(3,0,0)));
        during(2,0,false,||{assert_eq!(read(2),0);assert_eq!(stats(),(0,1,0));});
    }
}
