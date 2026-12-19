//! Physical dodge-button edges from the native input module; HKS owns motion.
use crate::{read_ptr,read_i32,has_effect};
use std::sync::Mutex;
pub const OWNER:i32=8870100;
pub const COOLDOWN:i32=8870101;
pub const ALLOWED:i32=8870102;
pub const REQUEST:i32=8870103;
pub const MOTION_RECEIPT:i32=8870104;
#[derive(Default)]struct Input{identity:(u64,usize,u64,usize),initialized:bool,held:bool,first:Option<f64>,pending:f64}
static INPUT:Mutex<Input>=Mutex::new(Input{identity:(0,0,0,0),initialized:false,held:false,first:None,pending:0.});
impl Input{
 fn step(&mut self,held:bool,allowed:bool,cooldown:bool,request:bool,dt:f64)->bool{
  if !dt.is_finite()||dt<=0.||dt>1.{self.initialized=false;self.first=None;return false;}
  if !self.initialized{self.initialized=true;self.held=held;self.first=None;return false;}
  let edge=held&&!self.held;self.held=held;
  if let Some(t)=self.first.as_mut(){*t+=dt;}
  if !allowed||cooldown||request||self.pending>0.{self.first=None;return false;}
  if !edge{return false;}
  if self.first.is_some_and(|t|t<0.6){self.first=None;return true;}
  self.first=Some(0.);false
 }
}
pub fn reset(){if let Ok(mut s)=INPUT.lock(){*s=Input::default();}}
pub unsafe fn update(p:usize,base:usize,dt:f32){
 if p==0||base==0{return;}let manager=read_ptr(p+0x190);if manager==0{return;}
 let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 let stats=crate::native_actor::stats(p);let modules=read_ptr(p+0x1b8);let input=if modules==0{0}else{read_ptr(modules+0x80)};
 if !crate::is_local(p,base)||stats==0||input==0||read_i32(stats+0x140)<=0||!has_effect(p,OWNER,base)||has_effect(p,102100,base)||has_effect(p,crate::reward_cycle_runtime::RESET,base){reset();if has_effect(p,REQUEST,base){remove(manager,REQUEST);}return;}
 let identity=(crate::reward_bridge::current_scope(),p,read_ptr(p+8)as u64,input);
 let held=(read_ptr(input+0x10)|read_ptr(input+0x20))&0x20!=0;
 let allowed=has_effect(p,ALLOWED,base);let cooldown=has_effect(p,COOLDOWN,base);let request=has_effect(p,REQUEST,base);
 let Ok(mut s)=INPUT.lock()else{return;};if s.identity!=identity{*s=Input{identity,..Default::default()};}
 if s.pending>0.{
  if cooldown{s.pending=0.;}else if !allowed{s.pending=0.;if request{remove(manager,REQUEST);}}else if dt.is_finite()&&dt>0.{s.pending=(s.pending-f64::from(dt)).max(0.);if s.pending==0.&&request{remove(manager,REQUEST);}}
 }
 if s.step(held,allowed,cooldown,request,f64::from(dt)){
  let add:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::reward_risk::ADD_RVA);
  if add(p,REQUEST,0)!=0&&has_effect(p,REQUEST,base){s.pending=0.6;}
 }
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn physical_edges_strict_interval_no_held_repeat_and_acceptance_gate(){
  let mut s=Input::default();assert!(!s.step(true,true,false,false,0.1));assert!(!s.step(false,true,false,false,0.1));assert!(!s.step(true,true,false,false,0.1));assert!(!s.step(true,true,false,false,0.1));assert!(!s.step(false,true,false,false,0.1));assert!(s.step(true,true,false,false,0.1));
  s=Input::default();s.step(false,true,false,false,0.1);s.step(true,true,false,false,0.1);s.step(false,true,false,false,0.3);assert!(!s.step(true,true,false,false,0.3));
  for (allowed,cd,request)in[(false,false,false),(true,true,false),(true,false,true)]{s=Input::default();s.step(false,true,false,false,0.1);s.step(true,true,false,false,0.1);s.step(false,allowed,cd,request,0.1);assert!(!s.step(true,allowed,cd,request,0.1));}
  s=Input::default();s.step(false,true,false,false,0.1);s.step(true,true,false,false,0.1);assert!(!s.step(false,true,false,false,0.));assert!(!s.step(true,true,false,false,0.1));
 }
}
