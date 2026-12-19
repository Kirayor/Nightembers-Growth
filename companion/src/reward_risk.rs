//! Source-exact crawl clip output. No normal movement or animation-speed edits.
use crate::{read_ptr,read_i32,has_effect,ACTIVE,BASE};
use std::{ptr,sync::atomic::{AtomicPtr,Ordering}};
use std::cell::Cell;
pub const SAVIOR:i32=8820200;
pub const COOLDOWN:i32=8820201;
pub const PROTECTION:i32=8820202;
pub const DIRECT_RVA:usize=0x43d260;
pub const DIRECT_PATTERN:&str="48 8B C4 48 89 58 20 55 56 57 41 54 41 55 41 56 41 57 48 8D 68 A9 48 81 EC 00 01 00 00";
pub const ADD_PATTERN:&str="48 8B C4 48 89 58 08 48 89 70 10 57 48 81 EC E0 00 00 00 0F 28 05 66 BA F2 02 48 8B F1 0F";
pub const ADD_RVA:usize=0x3c7fd0;
pub static DIRECT_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static HP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
thread_local!{static DIRECT:Cell<usize>=const{Cell::new(0)};static PAYMENT:Cell<usize>=const{Cell::new(0)};}
struct DirectScope(usize);
struct PaymentScope(usize);
impl Drop for PaymentScope{fn drop(&mut self){PAYMENT.with(|s|s.set(self.0));}}
pub unsafe fn protected(actor:usize)->bool{count(actor,PROTECTION).is_some_and(|n|n>0)}
pub unsafe fn payment(actor:usize,stats:usize,next:i32,base:usize)->i32{
 let _scope=PaymentScope(PAYMENT.with(|s|s.replace(stats)));life(actor,stats,next,base)
}
impl Drop for DirectScope{fn drop(&mut self){DIRECT.with(|s|s.set(self.0));}}
pub unsafe extern "system" fn direct(module:usize,source:usize,hit:usize,flag:u8,extra:u8)->u64{
 let original:unsafe extern "system" fn(usize,usize,usize,u8,u8)->u64=std::mem::transmute(DIRECT_ORIGINAL.load(Ordering::Acquire));
 let actor=if ACTIVE.load(Ordering::Acquire)&&module!=0{read_ptr(module+8)}else{0};let stats=crate::native_actor::stats(actor);
 let _scope=DirectScope(DIRECT.with(|s|s.replace(stats)));original(module,source,hit,flag,extra)
}
unsafe fn count(actor:usize,effect:i32)->Option<u32>{
 let manager=read_ptr(actor+0x190);if manager==0{return None;}let mut node=read_ptr(manager+8);let mut n=0;
 for _ in 0..65536{
  if node==0{return Some(n);}
  if read_i32(node+8)==effect&&ptr::read_unaligned((node+0x68)as*const u32)&0x800c0003==0&&(effect==SAVIOR||ptr::read_unaligned((node+0x4c)as*const f32)>0.){n+=1;}
  let next=read_ptr(node+0x38);if next==node{return None;}node=next;
 }None
}
unsafe fn life(actor:usize,stats:usize,next:i32,base:usize)->i32{
 let current=read_i32(stats+0x140);
 if next>=current||current<=0||!crate::is_local(actor,base)||!has_effect(actor,SAVIOR,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return next;}
 if count(actor,PROTECTION).is_some_and(|n|n>0){return current;}
 if next>0||!(DIRECT.with(|s|s.get()==stats)||PAYMENT.with(|s|s.get()==stats)){return next;}
 let Some(owned)=count(actor,SAVIOR)else{return next;};let Some(used)=count(actor,COOLDOWN)else{return next;};if owned<=used{return next;}
 let add:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+ADD_RVA);
 if add(actor,PROTECTION,0)==0||!count(actor,PROTECTION).is_some_and(|n|n>0){return next;}
 if add(actor,COOLDOWN,0)!=0&&count(actor,COOLDOWN)==Some(used+1){return 1;}
 let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);remove(read_ptr(actor+0x190),PROTECTION);next
}
pub unsafe extern "system" fn hp(stats:usize,next:i32,reset:u8,rate:f32,window:f32,refresh:u8)->usize{
 let original:unsafe extern "system" fn(usize,i32,u8,f32,f32,u8)->usize=std::mem::transmute(HP_ORIGINAL.load(Ordering::Acquire));
 let base=BASE.load(Ordering::Acquire);
 let value=if ACTIVE.load(Ordering::Acquire)&&stats!=0{let actor=read_ptr(stats+8);if actor!=0{life(actor,stats,next,base)}else{next}}else{next};
 original(stats,value,reset,rate,window,refresh)
}
pub const CRAWL:i32=8848500;
pub const CLIP_RVA:usize=0x15de9c0;
pub const CLIP_PATTERN:&str="48 8B C4 48 89 50 10 57 41 54 41 57 48 83 EC 70 48 8B F9 4D 8B E1 48 8B 89 D8 00 00 00";
pub const CRAWL_TAG:u64=0x4d42435241570001;
pub static CLIP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
type Clip=unsafe extern "system" fn(usize,usize,usize,usize,f32);
pub unsafe extern "system" fn clip(generator:usize,context:usize,children:usize,output:usize,time:f32){
 let original:Clip=std::mem::transmute(CLIP_ORIGINAL.load(Ordering::Acquire));
 original(generator,context,children,output,time);
 crawl(generator,context,output,BASE.load(Ordering::Acquire));
}
pub unsafe fn crawl(generator:usize,context:usize,output:usize,base:usize){
 if !ACTIVE.load(Ordering::Acquire)||generator==0||context==0||output==0||read_ptr(generator+0x40)as u64!=CRAWL_TAG{return;}
 let binding=read_ptr(generator+0xd8);if binding==0||read_ptr(binding+0x40)&!1==0{return;}
 let character=read_ptr(context);if character==0{return;}let actor=read_ptr(character+0x28);
 if actor==0||!crate::is_local(actor,base)||ptr::read((actor+0x710)as*const u8)!=1||!has_effect(actor,CRAWL,base)||!has_effect(actor,102100,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return;}
 let buffer=read_ptr(output);if buffer==0{return;}let size=read_i32(buffer);let tracks=read_i32(buffer+4);let offset=read_i32(buffer+0x34);
 if size<0x80||tracks<=0||offset<0x50||offset>size-0x30||ptr::read((buffer+0x40)as*const u8)&1!=0{return;}
 let p=buffer+offset as usize;let x=ptr::read_unaligned(p as*const f32);let z=ptr::read_unaligned((p+8)as*const f32);
 if [x,z,x*2.,z*2.].iter().all(|v|v.is_finite()){ptr::write_unaligned(p as*mut f32,x*2.);ptr::write_unaligned((p+8)as*mut f32,z*2.);}
}

#[cfg(test)]#[path="reward_risk_tests.rs"]mod native_tests;
