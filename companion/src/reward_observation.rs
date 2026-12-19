//! Read-only, throttled snapshots of the local player's attached effect nodes.
use std::{collections::BTreeMap,ptr,sync::Mutex};
use crate::{read_ptr,read_i32,reward_bridge::{Reply,ABI,APPLIED}};
pub const PREFIX:u64=0xffff_fffc_00000000;
pub const NOISY_TICKET:u64=u64::MAX-3;
pub const SAGE_TICKET:u64=u64::MAX-4;
pub const DRINK_TICKET:u64=u64::MAX-5;
const OFFSETS:[usize;18]=[56,60,64,68,476,16,20,24,224,40,44,48,52,464,740,744,752,28];
#[derive(Clone)]struct Detail{count:u32,remaining:f32,rates:[u32;18],flags:u32,icon:i32}
struct Snapshot{scope:u64,time:u64,rows:BTreeMap<i32,Detail>,noisy:Option<[u32;3]>,sage:([u32;3],u64)}
static CACHE:Mutex<Snapshot>=Mutex::new(Snapshot{scope:0,time:0,rows:BTreeMap::new(),noisy:None,sage:([0;3],0)});

// Called only on the same game-thread callback as existing effect readers.
// No mutation, target scan, or damage hook is installed by these diagnostics.
unsafe fn collect(manager:usize)->Option<BTreeMap<i32,Detail>>{
 if manager==0{return None;}let mut node=read_ptr(manager+8);let mut rows=BTreeMap::new();
 let mut seen=std::collections::HashSet::new();
 for _ in 0..2048{
  if node==0{return Some(rows);}if !seen.insert(node){return None;}
  let id=read_i32(node+8);let flags=ptr::read_unaligned((node+0x68)as*const u32);
  if (1..100_000_000).contains(&id)&&flags&0x800c0003==0{
   let remaining=ptr::read_unaligned((node+0x4c)as*const f32);let row=read_ptr(node);
   if row!=0&&remaining.is_finite(){
    let rates=OFFSETS.map(|o|ptr::read_unaligned((row+o)as*const u32));
    rows.entry(id).and_modify(|v:&mut Detail|{v.count+=1;v.remaining=v.remaining.max(remaining);})
        .or_insert(Detail{count:1,remaining,rates,flags,icon:read_i32(row)});
   }
  }node=read_ptr(node+0x38);
 }None // Do not publish a partial list as evidence that other effects are absent.
}
pub unsafe fn update(actor:usize,base:usize,scope:u64,time:u64){
 let Ok(mut c)=CACHE.lock()else{return;};
 if scope==0{c.scope=0;c.rows.clear();return;}
 if c.scope==scope&&time>=c.time&&time-c.time<250{return;}
 if let Some(rows)=collect(read_ptr(actor+0x190)){
  let duplicate=|rows:&BTreeMap<i32,Detail>|{
   let mut groups:BTreeMap<i32,u32>=BTreeMap::new();
   for row in rows.values().filter(|row|row.icon>0){*groups.entry(row.icon).or_default()+=row.count;}
   rows.iter().filter(|(_,row)|row.count>=8||groups.get(&row.icon).is_some_and(|&n|n>=8))
       .map(|(&id,row)|(id,row.icon,row.count.div_ceil(4))).take(16).collect::<Vec<_>>()
  };
  let crowded=duplicate(&rows);
  if !crowded.is_empty() && (c.scope!=scope || crowded!=duplicate(&c.rows)){
   crate::nlog_info!("Nightembers repeated active effects (id, icon, groups of four): {:?}",crowded);
  }
  let noisy=if !crate::has_effect(actor,crate::noisy::OWNER,base){Some([0,0,1f32.to_bits()])}else{
   crate::NOISY.get().and_then(|s|s.try_lock().ok()).and_then(|s|s.observation(actor,crate::native_actor::stats(actor)))
  };
  let sage=crate::reward_afflictions::observe_sage(actor,base,scope);
  *c=Snapshot{scope,time,rows,noisy,sage};
 }
 else{c.scope=0;c.rows.clear();}
}
pub fn poll(scope:u64,ticket:u64)->Option<Reply>{
 if ticket==NOISY_TICKET||ticket==SAGE_TICKET||ticket==DRINK_TICKET{
  let c=CACHE.lock().ok()?;let now=unsafe{crate::GetTickCount64()};
  let ready=scope!=0&&scope==c.scope&&now>=c.time&&now-c.time<=1000;
  let values=if ticket==NOISY_TICKET{c.noisy}else if ticket==SAGE_TICKET{Some(c.sage.0)}else{
   let active=c.rows.iter().filter(|(id,v)|crate::runtime::is_drinking_effect(**id)&&v.remaining>0.).map(|(_,v)|v.remaining).collect::<Vec<_>>();
   Some([active.len()as u32,active.iter().copied().reduce(f32::min).unwrap_or(0.).to_bits(),active.iter().copied().reduce(f32::max).unwrap_or(0.).to_bits()])
  };
  return Some(Reply{abi:ABI,status:if ready&&values.is_some(){APPLIED}else{0},ticket,
   ball:if ticket==SAGE_TICKET{c.sage.1}else{c.time},revision:if ticket==NOISY_TICKET{33}else if ticket==SAGE_TICKET{34}else{35},handles:values.unwrap_or([0;3])});
 }
 if ticket>>32!=PREFIX>>32{return None;}
 let id=((ticket as u32)>>3)as i32;let page=(ticket&7)as usize;
 let c=CACHE.lock().ok()?;let now=unsafe{crate::GetTickCount64()};
 let ready=scope!=0&&scope==c.scope&&now>=c.time&&now-c.time<=1000&&page<=6;
 let mut handles=[0;3];
 if ready{if let Some(v)=c.rows.get(&id){
  if page==0{handles=[v.count,v.remaining.to_bits(),v.flags];}
  else{handles.copy_from_slice(&v.rates[(page-1)*3..page*3]);}
 }}
 Some(Reply{abi:ABI,status:if ready{APPLIED}else{0},ticket,ball:c.time,revision:32,handles})
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn reads_rates_and_timer_without_modifying_nodes_and_rejects_cycles(){unsafe{
  let mut row=vec![0u32;256];for o in OFFSETS{row[o/4]=1f32.to_bits();}row[56/4]=1.25f32.to_bits();row[20/4]=0.2f32.to_bits();
  let mut node=vec![0usize;16];node[0]=row.as_ptr()as usize;
  ptr::write_unaligned((node.as_mut_ptr()as usize+8)as*mut i32,99045001);
  ptr::write_unaligned((node.as_mut_ptr()as usize+0x4c)as*mut f32,5.5);
  let manager=[0usize,node.as_ptr()as usize];let original=node.clone();
  let result=collect(manager.as_ptr()as usize).unwrap();let d=&result[&99045001];
  assert_eq!(d.count,1);assert_eq!(d.remaining,5.5);assert_eq!(f32::from_bits(d.rates[0]),1.25);assert_eq!(f32::from_bits(d.rates[6]),0.2);assert_eq!(node,original);
  node[0x38/8]=node.as_ptr()as usize;assert!(collect(manager.as_ptr()as usize).is_none());
  node[0x38/8]=0;ptr::write_unaligned((node.as_mut_ptr()as usize+0x68)as*mut u32,1);assert!(collect(manager.as_ptr()as usize).unwrap().is_empty());
 }}
 #[test]fn unsupported_and_stale_queries_do_not_return_live_parameters(){assert!(poll(1,20).is_none());assert_eq!(poll(1,PREFIX|((99045001u64)<<3)).unwrap().status,0);}
}
