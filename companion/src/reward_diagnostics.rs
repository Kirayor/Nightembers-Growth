//! Read-only game-thread samples on the existing reward poll ABI.
use std::sync::{Mutex,atomic::{AtomicBool,Ordering}};
use crate::reward_bridge::{Reply,ABI,APPLIED};
#[path="reward_observation.rs"] mod observation;
pub const ROOT_TICKET:u64=u64::MAX;
pub const CHILD_TICKET:u64=u64::MAX-1;
pub const BLOOD_TICKET:u64=u64::MAX-2;
// Explicit source child effects; presence/removal is evidence of that effect,
// never proof that an attack caused the promised damage.
pub const CHILDREN:[i32;37]=[99045100,95000701,95000702,95000601,95000602,95000603,95000801,95003401,
 8817201,8817202,8817203,8817210,8817211,8817212,8817213,8817214,8817215,8817216,8817217,8817218,8817219,
 8817220,8817221,8817222,8817223,8817224,8817225,8817226,8817227,8817228,8817229,8818501,8818502,8818504,95002703,95002707,95002708];
#[derive(Default)]struct Blood{scope:u64,hits:u32,pulses:u32}
static BLOOD:Mutex<Blood>=Mutex::new(Blood{scope:0,hits:0,pulses:0});
fn blood_counts(scope:u64,event:Option<bool>)->[u32;3]{
 let Ok(mut b)=BLOOD.lock()else{return [0;3];};
 if scope==0{return [0;3];}if b.scope!=scope{*b=Blood{scope,..Blood::default()};}
 if let Some(hit)=event{if hit{b.hits=b.hits.saturating_add(1);}else{b.pulses=b.pulses.saturating_add(1);}}
 [b.hits,b.pulses,0]
}
// Observe executed branches; never grants an effect or substitutes a damage receipt.
pub fn blood_event(hit:bool){if ENABLED.load(Ordering::Relaxed){blood_counts(crate::reward_bridge::current_scope(),Some(hit));}}
static ENABLED:AtomicBool=AtomicBool::new(false);
#[derive(Clone,Copy)]struct Sample{scope:u64,time:u64,roots:[u32;3],children:[u32;3]}
static SAMPLE:Mutex<Sample>=Mutex::new(Sample{scope:0,time:0,roots:[0;3],children:[0;3]});
fn bits(ids:&[i32],mut present:impl FnMut(i32)->bool)->[u32;3]{let mut out=[0;3];for(i,&id)in ids.iter().enumerate(){if present(id){out[i/32]|=1<<(i%32);}}out}
pub unsafe fn update(actor:usize,base:usize){
 if !ENABLED.load(Ordering::Relaxed){return;}
 let scope=crate::reward_bridge::current_scope();
 let now=crate::GetTickCount64();
 // Reports refresh less often than this. Avoid checking all 114 effect
 // markers on every player update once the workbench has connected.
 if scope!=0&&SAMPLE.lock().is_ok_and(|s|s.scope==scope&&now.saturating_sub(s.time)<250){return;}
 let s=capture(actor,base,scope);
 observation::update(actor,base,s.scope,s.time);
 if let Ok(mut target)=SAMPLE.lock(){*target=s;}
}
unsafe fn capture(actor:usize,base:usize,scope:u64)->Sample{
 let valid=scope!=0&&actor!=0&&base!=0&&crate::is_local(actor,base)&&crate::spatial_ready(actor)&&crate::read_ptr(actor+0x190)!=0;
 let mut roots=crate::reward_passives::EFFECTS;roots.sort_unstable();
 if valid{Sample{scope,time:crate::GetTickCount64(),roots:bits(&roots,|id|crate::has_effect(actor,id,base)||crate::reward_upgrades::owns(actor,id,base)),children:bits(&CHILDREN,|id|crate::has_effect(actor,id,base))}}
       else{Sample{scope:0,time:0,roots:[0;3],children:[0;3]}}
}
pub fn poll(scope:u64,ticket:u64)->Option<Reply>{
 if ticket>>32==observation::PREFIX>>32||matches!(ticket,observation::NOISY_TICKET|observation::SAGE_TICKET|observation::DRINK_TICKET){ENABLED.store(true,Ordering::Relaxed);return observation::poll(scope,ticket);}
 if ticket!=ROOT_TICKET&&ticket!=CHILD_TICKET&&ticket!=BLOOD_TICKET{return None;}
 ENABLED.store(true,Ordering::Relaxed);
 let s=*SAMPLE.lock().ok()?;let now=unsafe{crate::GetTickCount64()};
 let ready=s.scope==scope&&scope!=0&&now>=s.time&&now-s.time<=1000;
 Some(Reply{abi:ABI,status:if ready{APPLIED}else{0},ticket,ball:s.time,
  revision:if ticket==ROOT_TICKET{28}else if ticket==CHILD_TICKET{32}else{31},
  handles:if ticket==ROOT_TICKET{s.roots}else if ticket==CHILD_TICKET{s.children}else if ready{blood_counts(scope,None)}else{[0;3]}})
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn blood_observations_are_scoped_and_do_not_survive_a_new_run(){
  assert_eq!(blood_counts(901,Some(true)),[1,0,0]);assert_eq!(blood_counts(901,Some(false)),[1,1,0]);
  assert_eq!(blood_counts(901,None),[1,1,0]);assert_eq!(blood_counts(902,None),[0;3]);
 }
 #[test]fn sorted_bits_do_not_confuse_markers_with_effect_validation(){let mut ids=crate::reward_passives::EFFECTS;ids.sort_unstable();for i in 0..ids.len(){let b=bits(&ids,|id|id==ids[i]);assert_eq!(b[i/32],1<<(i%32));assert_eq!(b.iter().map(|v|v.count_ones()).sum::<u32>(),1);}assert_eq!(bits(&CHILDREN,|_|false),[0;3]);}
 #[test]fn diagnostics_poll_never_queues_game_commands_and_rejects_unready_scope(){assert!(poll(1,77).is_none());assert_eq!(poll(1,ROOT_TICKET).unwrap().status,0);}
 #[test]fn actual_local_effect_reader_caches_presence_and_removal_without_applying_effects(){unsafe{
  use crate::win::*;use std::ptr;
  unsafe extern "system" fn has(manager:usize,id:i32)->u8{let ids=std::slice::from_raw_parts(manager as*const i32,2);ids.contains(&id)as u8}
  let memory=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);assert!(!memory.is_null());let base=memory as usize;
  let mut code=vec![0x48,0xb8];code.extend((has as*const()as usize).to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+crate::HAS_EFFECT_RVA)as*mut u8,code.len());
  let mut world=vec![0usize;0x17500/8];let mut actor=vec![0usize;0x800/8];let mut modules=[0usize;16];let mut ids=[99045000,99045100];
  let p=actor.as_mut_ptr()as usize;world[0x174e8/8]=p;actor[0x60/8]=1;actor[0x1b8/8]=modules.as_mut_ptr()as usize;modules[0x68/8]=1;actor[0x190/8]=ids.as_mut_ptr()as usize;
  ptr::write((base+crate::WORLD_RVA)as*mut usize,world.as_ptr()as usize);
  let s=capture(p,base,7);let mut roots=crate::reward_passives::EFFECTS;roots.sort_unstable();let i=roots.iter().position(|id|*id==99045000).unwrap();
  assert_ne!(s.roots[i/32]&(1<<(i%32)),0);assert_eq!(s.children[0]&1,1);assert_eq!(ids,[99045000,99045100]);
  *SAMPLE.lock().unwrap()=s;assert_eq!(poll(7,ROOT_TICKET).unwrap().status,APPLIED);assert_eq!(poll(8,ROOT_TICKET).unwrap().status,0);
  ids[1]=0;let gone=capture(p,base,7);assert_eq!(gone.children,[0;3]);assert_ne!(gone.roots[i/32]&(1<<(i%32)),0);
  actor[0x190/8]=0;assert_eq!(capture(p,base,7).scope,0);world[0x174e8/8]=0;assert_eq!(capture(p,base,7).scope,0);*SAMPLE.lock().unwrap()=Sample{scope:0,time:0,roots:[0;3],children:[0;3]};assert_ne!(VirtualFree(memory,0,MEM_RELEASE),0);
 }}
}
