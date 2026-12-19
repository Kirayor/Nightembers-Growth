//! MoreBuff marked ordinary-heavy charge clips; never the actor speed getter.
use crate::{read_ptr,has_effect,ACTIVE,BASE};
use std::{ptr,sync::atomic::{AtomicPtr,Ordering}};
pub const BLUE:i32=8819500;
pub const PURPLE:i32=8819600;
pub const TAG:u64=0x4d42414354430001;
pub const UPDATE_RVA:usize=0x15dfdf0;
pub const UPDATE_PATTERN:&str="48 8B C4 48 89 58 10 57 48 81 EC B0 00 00 00 48 8B D9 0F 29 78 D8 48 8B 89 D8 00 00 00";
pub static UPDATE_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
type Update=unsafe extern "system" fn(usize,usize,f32)->usize;
fn charge_factor(blue:bool,purple:bool)->f64{if purple{1./0.7}else if blue{1./0.8}else{1.}}
fn timestep(dt:f32,factor:f64,duration:f32,start:f32,end:f32,time:f32,speed:f32,enforced:f32)->f32{
 if ![dt,duration,start,end,time,speed,enforced].iter().all(|v|v.is_finite())||dt<=0.||speed<=0.||factor<=1.{return dt;}
 let length=f64::from(duration)-f64::from(start)-f64::from(end);
 let rate=f64::from(speed)*if enforced>0.&&length>0.{length/f64::from(enforced)}else{1.};
 let remaining=(f64::from(duration)-f64::from(end)-f64::from(time))/rate;
 if remaining<=0.||!remaining.is_finite(){return dt;}
 let result=(f64::from(dt)*factor).min(remaining.max(f64::from(dt)));
 if result.is_finite()&&result<=f64::from(f32::MAX){result as f32}else{dt}
}
unsafe fn scale(clip:usize,context:usize,dt:f32,base:usize)->f32{
 if !ACTIVE.load(Ordering::Acquire)||base==0||clip==0||context==0||read_ptr(clip+0x40)as u64!=TAG{return dt;}
 let character=read_ptr(context);if character==0{return dt;}let actor=read_ptr(character+0x28);
 if actor==0||!crate::is_local(actor,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return dt;}
 let factor=charge_factor(has_effect(actor,BLUE,base),has_effect(actor,PURPLE,base));
 if factor==1.||ptr::read((clip+0xc4)as*const u8)!=0{return dt;}
 let binding=read_ptr(clip+0xd8);if binding==0{return dt;}let animation=read_ptr(binding+0x40)&!1;if animation==0{return dt;}let data=read_ptr(animation+0x20);if data==0{return dt;}
 let f=|p|ptr::read_unaligned(p as*const f32);
 timestep(dt,factor,f(data+0x1c),f(clip+0xac),f(clip+0xb0),f(clip+0x140),f(clip+0xb8),f(clip+0xbc))
}
pub unsafe extern "system" fn update(clip:usize,context:usize,dt:f32)->usize{
 let original:Update=std::mem::transmute(UPDATE_ORIGINAL.load(Ordering::Acquire));
 original(clip,context,scale(clip,context,dt,BASE.load(Ordering::Acquire)))
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn charge_time_only_highest_quality_and_one_completion(){
  for (factor,expected)in[(1./0.8,0.125),(1./0.7,1./7.),(charge_factor(true,true),1./7.)]{assert!((timestep(0.1,factor,2.,0.,0.,0.,1.,0.)-expected).abs()<1e-6);}
  assert!((timestep(0.1,4.,1.,0.,0.,0.85,1.,0.)-0.15).abs()<1e-6);
  assert_eq!(timestep(0.1,4.,1.,0.,0.,0.95,1.,0.),0.1);
  assert_eq!(timestep(0.1,4.,1.,0.,0.,1.,1.,0.),0.1);
  assert_eq!(timestep(0.1,4.,2.,0.2,0.3,1.,2.,3.),0.4);
  for dt in [0.,-1.,f32::INFINITY]{assert_eq!(timestep(dt,2.,1.,0.,0.,0.,1.,0.),dt);}
 }
}
