//! Ququ uses the existing authenticated helper team transport and local scope.
//! IPC only exchanges cached observations/leases; engine calls stay game-thread.
use crate::{has_effect,read_i32,read_ptr,native_actor};
use std::{ptr,sync::Mutex};
pub const OWNER:i32=99045700;
pub const SUPPORT:i32=99045701;
pub const LEASE_KIND:u32=12;
#[derive(Clone,Copy,Default)]struct Sample{scope:u64,time:u64,map:u32,flags:u32}
#[derive(Clone,Copy,Default)]struct Lease{scope:u64,map:u32,until:u64,on:bool}
static SAMPLE:Mutex<Sample>=Mutex::new(Sample{scope:0,time:0,map:0,flags:0});
static LEASE:Mutex<Lease>=Mutex::new(Lease{scope:0,map:0,until:0,on:false});
pub fn poll(scope:u64)->Option<crate::reward_bridge::Reply>{
 let s=*SAMPLE.lock().ok()?;let now=unsafe{crate::GetTickCount64()};
 if scope==0||scope!=s.scope||now<s.time||now-s.time>500{return None;}
 Some(crate::reward_bridge::Reply{abi:1,status:crate::reward_bridge::APPLIED,ticket:0,ball:s.time,revision:1,handles:[s.map,s.flags,0]})
}
pub fn submit(r:&crate::reward_bridge::Request)->u32{
 use crate::reward_bridge::{APPLIED,FAILED,STALE};
 if r.abi!=1||r.kind!=LEASE_KIND||r.ticket==0||r.scope==0||r.ball!=0||r.revision!=0||r.slot!=0||r.goods[0]>1||r.goods[1]!=1000||r.goods[2]!=0||r.tiers!=[0;3]||r.refresh_mask!=0||r.reserved!=0||r.position!=[0.;3]{return FAILED;}
 if r.scope!=crate::reward_bridge::current_scope(){return STALE;}
 let Ok(mut l)=LEASE.lock()else{return FAILED;};*l=Lease{scope:r.scope,map:r.map,until:unsafe{crate::GetTickCount64()}+1000,on:r.goods[0]!=0};APPLIED
}
pub unsafe fn update(actor:usize,base:usize){
 let scope=crate::reward_bridge::current_scope();let mut s=Sample::default();
 if actor!=0&&base!=0&&scope!=0&&crate::is_local(actor,base)&&crate::spatial_ready(actor){
  let get:unsafe extern "system" fn(usize,*mut i32)->*const i32=std::mem::transmute(base+0x3d0040);let mut map=-1;
  if !get(actor,&mut map).is_null()&&map>=0{
   let stats=native_actor::stats(actor);let down=ptr::read((actor+0x710)as*const u8);let combat=stats!=0&&read_i32(stats+0x140)>0&&down==0;
   let flags=u32::from(has_effect(actor,OWNER,base))|u32::from(down==1)<<1|u32::from(combat)<<2;
   s=Sample{scope,time:crate::GetTickCount64(),map:map as u32,flags};
  }
 }
 if let Ok(mut value)=SAMPLE.lock(){*value=s;}
 let on=LEASE.lock().is_ok_and(|l|l.on&&l.scope==s.scope&&s.scope!=0&&l.map==s.map&&s.flags&4!=0&&s.time<l.until)&&!has_effect(actor,crate::reward_cycle_runtime::RESET,base);
 if actor!=0&&read_ptr(actor+0x190)!=0{
  if on&&!has_effect(actor,SUPPORT,base){let add:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);add(actor,SUPPORT,0);}
  else if !on&&has_effect(actor,SUPPORT,base){let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);remove(read_ptr(actor+0x190),SUPPORT);}
 }
}
pub fn reset(){if let Ok(mut l)=LEASE.lock(){*l=Lease::default();}if let Ok(mut s)=SAMPLE.lock(){*s=Sample::default();}}

#[cfg(test)]#[path="reward_team_tests.rs"]mod tests;
