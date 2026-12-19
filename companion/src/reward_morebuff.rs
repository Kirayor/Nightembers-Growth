//! Verified MoreBuff parameter families on the existing effect/cost/hit entries.
use crate::{has_effect,read_ptr,read_i32,native_actor};
use std::{sync::Mutex,collections::HashMap,time::{Duration,Instant}};
pub const OWNERS:[i32;7]=[8818600,8818700,8818800,8847900,8848000,8841100,8841200];
pub const ARM:i32=99045400;
pub const RELATION_RVA:usize=0x52cb90;
pub const RELATION_PATTERN:&str="40 55 56 57 41 56 41 57 48 83 EC 20 49 8B 40 10 4C 8B F2 4C 8B F9";
#[derive(Default)]struct State{actor:usize,stats:usize,held:[bool;7],jump:bool,landing:Option<Instant>,paid:i32,spent:bool,events:HashMap<u64,bool>}
static STATE:Mutex<Option<State>>=Mutex::new(None);
fn synchronize(s:&mut State,actor:usize,stats:usize,held:[bool;7],alive:bool){
 if !alive||s.actor!=actor||s.stats!=stats{*s=State{actor,stats,..State::default()};}
 if s.held[..3]!=held[..3]{s.events.clear();}
 s.held=if alive{held}else{[false;7]};
 if !s.held[5]&&!s.held[6]{s.jump=false;s.landing=None;s.paid=0;s.spent=false;}
}
unsafe fn life(actor:usize,base:usize)->Option<(usize,[bool;7])>{
 if actor==0||!crate::is_local(actor,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return None;}
 let stats=native_actor::stats(actor);if stats==0||native_actor::incapacitated(actor,stats){return None;}
 let mut held=OWNERS.map(|id|has_effect(actor,id,base));
 for range in [0..3,3..5,5..7]{crate::reward_tiers::highest_only(&mut held[range]);}
 Some((stats,held))
}
unsafe fn lease(actor:usize,base:usize,id:i32,on:bool){
 let present=has_effect(actor,id,base);
 if on&&!present{let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);apply(actor,id,0);}
 else if !on&&present{let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);remove(read_ptr(actor+0x190),id);}
}
pub fn full_fp(current:i32,maximum:i32)->bool{maximum>0&&current>=maximum}
pub unsafe fn update(actor:usize,base:usize){
 let facts=life(actor,base);let (stats,held)=facts.unwrap_or((0,[false;7]));
 if actor==0||read_ptr(actor+0x190)==0{return;}
 let full=stats!=0&&full_fp(read_i32(stats+0x150),read_i32(stats+0x154));
 for (i,id) in [8847901,8848001].into_iter().enumerate(){lease(actor,base,id,full&&held[3+i]);}
 for i in 0..3{if !held[i]{lease(actor,base,OWNERS[i]+1,false);}}
 let graph=crate::ram_stagger::graph(actor,base);
 let jumping=if held[5]||held[6]{graph.is_some_and(|g|{let query:unsafe extern "system" fn(usize,*const u8)->u8=std::mem::transmute(base+crate::ram_stagger::NODE_RVA);query(g,c"NewJump LayerGenerator".as_ptr()as*const u8)!=0||query(g,c"Fall_SM".as_ptr()as*const u8)!=0})}else{false};
 if let Ok(mut store)=STATE.lock(){let s=store.get_or_insert_with(State::default);synchronize(s,actor,stats,held,facts.is_some());
  if !jumping && s.jump && s.landing.get_or_insert_with(Instant::now).elapsed() >= Duration::from_millis(250) {
   s.jump=false;s.landing=None;s.paid=0;s.spent=false;
  }
  s.events.retain(|handle,settled|{let npc=native_actor::resolve(base,*handle);if npc==0{return false;}let down=crate::has_state(npc,434,base)||has_effect(npc,5805,base);if !*settled{*settled=true;true}else{down}});
 }
}
pub unsafe fn pulse(actor:usize,effect:i32,base:usize)->bool{
 if effect!=ARM{return false;}
 if let Some((stats,held))=life(actor,base){if held[5]||held[6]{if let Ok(mut store)=STATE.lock(){let s=store.get_or_insert_with(State::default);synchronize(s,actor,stats,held,true);if !s.jump||s.landing.is_some(){s.jump=true;s.landing=None;s.paid=0;s.spent=false;}}}}
 true
}
pub unsafe fn paid(actor:usize,base:usize,before:i32,after:i32){
 if let Some((stats,held))=life(actor,base){if let Ok(mut store)=STATE.lock(){let s=store.get_or_insert_with(State::default);synchronize(s,actor,stats,held,true);if s.jump&&s.landing.is_none()&&!s.spent{s.paid=s.paid.saturating_add(before.saturating_sub(after).max(0));}}}
}
fn refund(paid:i32,blue:bool,purple:bool)->i32{((i64::from(paid.max(0))*(if purple{3}else if blue{2}else{0}))/10).min(i64::from(i32::MAX))as i32}
pub unsafe fn hit(target:usize,source:usize,hit:usize,before:i32,base:usize){
 if source==target||hit==0{return;}let Some((stats,held))=life(source,base)else{return;};
 let target_stats=native_actor::stats(target);if target_stats==0||read_i32(target_stats+0x140)>=before{return;}
 let mask=std::ptr::read_unaligned((hit+0x124)as*const[u32;8]);
 if !crate::cat_jump::is_jump(&mask)||!crate::jiahao::melee_attack(&mask){return;}
 let amount=if let Ok(mut store)=STATE.lock(){let s=store.get_or_insert_with(State::default);synchronize(s,source,stats,held,true);
  // A jump attack can deal damage just after the landing animation begins.
  // Keep that short landing window open for the same paid action.
  if !s.jump||s.spent||s.paid<=0||s.landing.is_some_and(|at|at.elapsed()>Duration::from_millis(250)){return;}
  s.spent=true;refund(s.paid,held[5],held[6])}else{0};
 if amount>0{let add:unsafe extern "system" fn(usize,i32,u8)=std::mem::transmute(base+crate::STAMINA_ADD_RVA);add(stats,amount,0);}
}
pub unsafe fn notified(npc:usize,effect:i32,base:usize){
 if !matches!(effect,5805|8818602)||native_actor::npc_id(npc,base).is_none(){return;}
 let world=read_ptr(base+crate::WORLD_RVA);if world==0{return;}let actor=read_ptr(world+0x174e8);
 let Some((stats,held))=life(actor,base)else{return;};if !held[..3].iter().any(|v|*v){return;}
 // Ask the same native relationship table used by accepted hit contacts.
 let mut row=[0u8;0x82];row[0x81]=1;let reference=[0usize,0,row.as_ptr()as usize];
 let relation:unsafe extern "system" fn(usize,usize,usize)->i32=std::mem::transmute(base+RELATION_RVA);
 if relation(actor,npc,reference.as_ptr()as usize)==0{return;}
 let a=crate::position(actor,base);let b=crate::position(npc,base);
 if !a[..3].iter().chain(b[..3].iter()).all(|v|v.is_finite())||a[..3].iter().zip(b[..3].iter()).map(|(a,b)|(a-b)*(a-b)).sum::<f32>()>225.{return;}
 let handle=read_ptr(npc+8)as u64;if handle==0||handle==u64::MAX{return;}
 {let Ok(mut store)=STATE.lock()else{return;};let s=store.get_or_insert_with(State::default);synchronize(s,actor,stats,held,true);if s.events.contains_key(&handle){return;}s.events.insert(handle,false);}
 let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);
 for i in 0..3{if held[i]{apply(actor,OWNERS[i]+1,0);}}
}
pub fn reset(){if let Ok(mut s)=STATE.lock(){*s=None;}}
#[cfg(test)]mod tests{use super::*;
 #[test]fn full_fp_is_real_cap_condition(){for (fp,cap,on)in[(0,0,false),(99,100,false),(100,100,true),(100,120,false),(120,100,true)]{assert_eq!(full_fp(fp,cap),on);}}
 #[test]fn refund_uses_paid_attack_once_and_highest_quality(){assert_eq!(refund(40,true,false),8);assert_eq!(refund(40,false,true),12);assert_eq!(refund(40,true,true),12);assert_eq!(refund(0,true,true),0);assert_eq!(refund(-20,true,true),0);assert_eq!(refund(9,true,false),1);}
 #[test]fn context_loss_and_owner_loss_drop_pending_action_and_events(){let mut s=State::default();synchronize(&mut s,1,2,[true;7],true);s.jump=true;s.paid=40;s.events.insert(7,true);synchronize(&mut s,1,2,[false;7],true);assert!(!s.jump&&s.paid==0&&s.events.is_empty());synchronize(&mut s,1,2,[true;7],true);s.jump=true;synchronize(&mut s,3,4,[true;7],true);assert!(!s.jump);synchronize(&mut s,3,4,[true;7],false);assert_eq!(s.held,[false;7]);}
}
#[cfg(test)]#[path="reward_morebuff_native_tests.rs"]mod native_tests;
