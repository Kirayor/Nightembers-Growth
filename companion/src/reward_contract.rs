//! Successful native spell-reference returns, scoped by the actual TAE event.
use crate::{read_ptr,read_i32,has_effect,ACTIVE,BASE};
use std::{ptr,cell::Cell,sync::{Mutex,atomic::{AtomicPtr,Ordering}}};
pub const OWNER:i32=8860600;
pub const CAST_RVA:usize=0x383d20;
pub const CAST2_RVA:usize=0x383ed0;
pub const CAST3_RVA:usize=0x3840d0;
pub const EVENT_RVA:usize=0x40eb30;
pub const HP_RVA:usize=0x427bc0;
pub const ICE_RVA:usize=0x431900;
pub const SENSE_RVA:usize=0x431810;
pub const SENSE_USE_RVA:usize=0x443080;
pub const REF_ADD_RVA:usize=0x3d1310;
pub static CAST_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static CAST2_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static CAST3_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static EVENT_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub const CAST_PATTERN:&str="48 89 5C 24 18 48 89 7C 24 20 55 48 8D 6C 24 A0 48 81 EC 60 01 00 00 48 8B 05 2A 22 76 03 48 33 C4 48 89 45 50 48 8B DA 48 8B F9 0F B6 41 14 3C 01 0F 85 2A 01 00 00 8B 49 48 85 C9 78 23 48 8D";
pub const CAST3_PATTERN:&str="40 53 48 83 EC 40 48 8B 01 48 8B D9 F3 0F 11 5C 24 30 4C 89 44 24 28 4C 8B 88 B8 01 00 00 8B 43 38 44 8B 43 18 89 44 24 20 49 8B 89 98 00 00 00 44 8B CA 8B 53 0C E8 E5 09 0B 00 84 C0 74 10 48";
pub const CAST2_PATTERN:&str="48 89 5C 24 20 55 56 57 48 8D 6C 24 A0 48 81 EC 60 01 00 00 48 8B 05 7D 20 76 03 48 33 C4 48 89 45 50 49 8B D8 48 8B F2 48 8B F9 0F B6 41 14 3C 01 0F 85 2F 01 00 00 8B 49 48 85 C9 78 2A 48 8D";
pub const EVENT_PATTERN:&str="48 89 5C 24 10 55 56 57 41 54 41 55 41 56 41 57 48 8D 6C 24 C0 48 81 EC 40 01 00 00 0F 29 B4 24 30 01 00 00 48 8B DA 48 8B F1 48 8D 95 80 00 00 00 48 8B 49 18 E8 26 02 FC FF 48 8B C8 E8 AE 2F";
pub const HP_PATTERN:&str="48 89 5C 24 10 48 89 74 24 18 57 48 83 EC 40 0F 29 74 24 30 0F 28 F3 41 0F B6 F0 8B FA 48 8B D9 85 D2 0F 8F 1C 01 00 00 F6 81 89 01 00 00 04 48 89 6C 24 50 0F 85 00 01 00 00 48 83 3D 36 77 7E";
pub const ICE_PATTERN:&str="48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 20 41 0F B6 E8 48 8B DA 48 8B F9 40 32 F6 E8 FA A7 FF FF 48 8B C8 E8 E2 28 FA FF 84 C0 0F 84 E7 00 00 00 40 84 ED 0F 85 DE 00 00 00 F6";
pub const SENSE_PATTERN:&str="48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 20 41 0F B6 E8 48 8B DA 48 8B F9 40 32 F6 E8 EA A8 FF FF 48 8B C8 E8 B2 19 01 00 84 C0 0F 84 A1 00 00 00 40 84 ED 0F 85 98 00 00 00 F6";
pub const SENSE_USE_PATTERN:&str="40 53 48 83 EC 20 0F B6 41 10 48 8B D9 84 C0 74 05 FE C8 88 41 10 E8 85 90 FE FF 48 8B C8 48 8B 10 FF 92 18 01 00 00 84 C0 74 1E 48 8B CB E8 6D 90 FE FF 48 8B C8 48 8B 10 FF 92 90 01 00 00 0F";
pub const REF_ADD_PATTERN:&str="48 89 5C 24 08 57 48 83 EC 20 33 DB 48 8B F9 84 D2 0F 84 E8 00 00 00 0F B6 D2 83 EA 01 0F 84 97 00 00 00 83 FA 01 0F 85 D3 00 00 00 48 8B 89 90 01 00 00 BA 8A 00 00 00 E8 D3 7A 13 00 84 C0 0F";
#[derive(Clone,Copy,Default)]struct Scope{actor:usize,animation:usize,start:u32,time:f32,valid:bool}
thread_local!{static SCOPE:Cell<Scope>=Cell::new(Scope::default());static DEPTH:Cell<u32>=const{Cell::new(0)};}
struct CastGuard(u32);impl CastGuard{fn enter()->Self{Self(DEPTH.with(|d|{let before=d.get();d.set(before+1);before}))}}impl Drop for CastGuard{fn drop(&mut self){DEPTH.with(|d|d.set(self.0));}}
struct ScopeGuard(Scope);impl Drop for ScopeGuard{fn drop(&mut self){SCOPE.with(|s|s.set(self.0));}}
#[derive(Clone,Copy,PartialEq,Eq)]struct Key{scope:u64,world:usize,actor:usize,handle:u64,stats:usize,animation:usize,start:u32,magic:i32}
struct Paid{key:Key,time:f32}
static PAID:Mutex<Vec<Paid>>=Mutex::new(Vec::new());
pub fn reset(){if let Ok(mut s)=PAID.lock(){s.clear();}}
unsafe fn local(base:usize)->usize{let w=read_ptr(base+crate::WORLD_RVA);if w==0{0}else{read_ptr(w+0x174e8)}}
unsafe fn eligible(actor:usize,base:usize)->bool{
 let stats=crate::native_actor::stats(actor);
 actor!=0&&stats!=0&&crate::is_local(actor,base)&&has_effect(actor,OWNER,base)&&!has_effect(actor,crate::reward_cycle_runtime::RESET,base)&&!crate::native_actor::incapacitated(actor,stats)
}
unsafe fn event_scope(owner:usize,event:usize,base:usize)->Scope{
 let actor=local(base);if owner==0||event==0||!eligible(actor,base)||read_ptr(owner+0x18)!=actor{return Scope::default();}
 let animation=read_ptr(event+8);let entry=read_ptr(event+0x20);if animation==0||entry==0{return Scope::default();}
 let start=ptr::read_unaligned(entry as*const f32);let time=ptr::read_unaligned((event+0x10)as*const f32);
 Scope{actor,animation,start:start.to_bits(),time,valid:start.is_finite()&&time.is_finite()}
}
pub unsafe extern "system" fn event(owner:usize,packet:usize)->usize{
 let original:unsafe extern "system" fn(usize,usize)->usize=std::mem::transmute(EVENT_ORIGINAL.load(Ordering::Acquire));
 let sample=if ACTIVE.load(Ordering::Acquire){event_scope(owner,packet,BASE.load(Ordering::Acquire))}else{Scope::default()};
 let _guard=ScopeGuard(SCOPE.with(|s|s.replace(sample)));original(owner,packet)
}
const CONSUME:[usize;10]=[0x1e,0x20,0x27,0x2b,0x49,0x61,0x64,0x65,0x66,0x67];
const REFERENCES:[usize;10]=[0x68,0x6c,0x70,0x78,0x7c,0x80,0x84,0x88,0x8c,0x90];
unsafe fn reference(context:usize,base:usize)->Option<(usize,i32)>{
 if context==0{return None;}let actor=read_ptr(context);if !eligible(actor,base){return None;}
 let magic=read_i32(context+0xc);let consume=ptr::read((context+0x14)as*const u8);let kind=read_i32(context+0x18);let slot=read_i32(context+0xac);
 if magic<0||consume>=2||kind<0||!(0..10).contains(&slot){return None;}
 let mut r=[u64::from(u32::MAX),0];let lookup:unsafe extern "system" fn(*mut u64,i32)->usize=std::mem::transmute(base+crate::echo_cost::RVA);lookup(r.as_mut_ptr(),magic);let row=r[1]as usize;
 if row==0||ptr::read((row+0x26)as*const u8)>1{return None;}
 let slot=slot as usize;let ty=ptr::read((row+0x94+slot)as*const u8);
 if ptr::read((row+CONSUME[slot])as*const u8)!=consume||ty>1{return None;}
 if ptr::read_unaligned((row+0x9e)as*const i16)>0&&ty==1{return None;}
 let extra=if consume==1{let get:unsafe extern "system" fn(usize,u8)->i32=std::mem::transmute(base+REF_ADD_RVA);get(actor,ptr::read((row+0x2e)as*const u8))}else{0};
 (i64::from(read_i32(row+REFERENCES[slot]))+i64::from(extra)==i64::from(kind)).then_some((actor,magic))
}
fn first(key:Key,time:f32)->bool{
 let Ok(mut paid)=PAID.lock()else{return false;};
 if let Some(i)=paid.iter().position(|p|p.key==key){let new=time<paid.remove(i).time;paid.push(Paid{key,time});return new;}
 if paid.len()==16{paid.remove(0);}paid.push(Paid{key,time});true
}
unsafe fn completed(context:usize,result:usize,base:usize){
 if !ACTIVE.load(Ordering::Acquire)||result&255==0{return;}let Some((actor,magic))=reference(context,base)else{return;};
 let stats=crate::native_actor::stats(actor);let scope=SCOPE.with(Cell::get);
 if scope.valid{
  if scope.actor!=actor{return;}
  let key=Key{scope:crate::reward_bridge::current_scope(),world:read_ptr(base+0x3c131c8),actor,handle:read_ptr(actor+8)as u64,stats,animation:scope.animation,start:scope.start,magic};
  if !first(key,scope.time){return;}
 }
 pay(actor,stats,base);
}
pub unsafe extern "system" fn cast(context:usize,request:usize)->usize{
 let original:unsafe extern "system" fn(usize,usize)->usize=std::mem::transmute(CAST_ORIGINAL.load(Ordering::Acquire));let guard=CastGuard::enter();let r=original(context,request);if guard.0==0{completed(context,r,BASE.load(Ordering::Acquire));}r
}
pub unsafe extern "system" fn cast2(context:usize,request:usize,extra:usize)->usize{
 let original:unsafe extern "system" fn(usize,usize,usize)->usize=std::mem::transmute(CAST2_ORIGINAL.load(Ordering::Acquire));let guard=CastGuard::enter();let r=original(context,request,extra);if guard.0==0{completed(context,r,BASE.load(Ordering::Acquire));}r
}
pub unsafe extern "system" fn cast3(context:usize,slot:i32,request:usize,charge:f32)->usize{
 let original:unsafe extern "system" fn(usize,i32,usize,f32)->usize=std::mem::transmute(CAST3_ORIGINAL.load(Ordering::Acquire));let guard=CastGuard::enter();let r=original(context,slot,request,charge);if guard.0==0{completed(context,r,BASE.load(Ordering::Acquire));}r
}
unsafe fn immortal(actor:usize,stats:usize,base:usize)->bool{
 if ptr::read((stats+0x189)as*const u8)&6!=0||ptr::read((base+0x3c0f2fb)as*const u8)!=0||ptr::read((base+0x3c0f2f4)as*const u8)!=0{return true;}
 let has:unsafe extern "system" fn(usize,u16)->u8=std::mem::transmute(base+crate::HAS_STATE_RVA);let effects=read_ptr(actor+0x190);
 if has(effects,143)!=0||has(effects,235)!=0{return true;}
 let modules=read_ptr(actor+0x1b8);let physical=if modules==0{0}else{read_ptr(modules+8)};
 physical!=0&&ptr::read_unaligned((physical+0x58)as*const u32)&(1<<17)!=0
}
#[repr(C,align(16))]struct Hit([u8;0x300]);
unsafe fn one_off(actor:usize,stats:usize,amount:i32,base:usize)->bool{
 let mut hit=Hit([0;0x300]);ptr::write_unaligned(hit.0.as_mut_ptr().add(0x280)as*mut i32,amount);
 let modules=read_ptr(actor+0x1b8);if modules==0{return false;}let physical=read_ptr(modules+8);
 let mut reference=[0usize;2];let common:unsafe extern "system" fn(*mut usize)->usize=std::mem::transmute(base+crate::reward_limiter::CAP_RVA);common(reference.as_mut_ptr());let row=reference[0];
 if row!=0{
  let buff=read_i32(row+0x2bc);let cooldown=read_i32(row+0x2c0);let cooling=cooldown>0&&has_effect(actor,cooldown,base);
  if cooling&&ptr::read((actor+0x1fb)as*const u8)&2!=0{return true;}
  let check:unsafe extern "system" fn(usize,usize,u8)->u8=std::mem::transmute(base+ICE_RVA);
  if buff>0&&cooldown>0&&!cooling&&check(stats,hit.0.as_ptr()as usize,0)!=0{
   let had=has_effect(actor,buff,base);let add:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::reward_risk::ADD_RVA);
   if add(actor,buff,0)!=0{
    if add(actor,cooldown,0)!=0&&has_effect(actor,cooldown,base){if physical!=0{let flag=(physical+0x30)as*mut u32;ptr::write_unaligned(flag,ptr::read_unaligned(flag)|0x4000);}return true;}
    if !had{let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);remove(read_ptr(actor+0x190),buff);}
   }
  }
 }
 let sense=read_ptr(modules+0x1a0);if sense==0{return false;}let before=ptr::read((sense+0x10)as*const u8);if before==0{return false;}
 let check:unsafe extern "system" fn(usize,usize,u8)->u8=std::mem::transmute(base+SENSE_RVA);if check(stats,hit.0.as_ptr()as usize,0)==0{return false;}
 let consume:unsafe extern "system" fn(usize)->usize=std::mem::transmute(base+SENSE_USE_RVA);consume(sense);
 if ptr::read((sense+0x10)as*const u8)>=before{return false;}
 if physical!=0{let flag=(physical+0x30)as*mut u32;ptr::write_unaligned(flag,ptr::read_unaligned(flag)|0x800);}true
}
unsafe fn pay(actor:usize,stats:usize,base:usize){
 let hp=read_i32(stats+0x140);let maximum=read_i32(stats+0x144);if hp<=0||maximum<=0||!eligible(actor,base){return;}
 let amount=(i64::from(maximum)*7/100)as i32;if amount==0||crate::reward_risk::protected(actor){return;}
 let mut next=hp.saturating_sub(amount).max(0);
 if next==0{
  if immortal(actor,stats,base){next=1;}else if one_off(actor,stats,amount,base){return;}else{next=crate::reward_risk::payment(actor,stats,next,base);}
 }
 let set:unsafe extern "system" fn(usize,i32,u8,f32,f32,u8)->usize=std::mem::transmute(base+HP_RVA);set(stats,next,0,0.,1.,0);
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn actual_animation_start_magic_identity_and_restart_deduplicate(){
  reset();let key=Key{scope:1,world:2,actor:3,handle:4,stats:5,animation:6,start:0,magic:4000};
  assert!(first(key,0.2));assert!(!first(key,0.2));assert!(!first(key,0.4));assert!(first(key,0.1));
  assert!(first(Key{magic:4001,..key},0.1));assert!(first(Key{start:0.1f32.to_bits(),..key},0.1));assert!(first(Key{scope:2,..key},0.1));reset();
 }
}
#[cfg(test)]#[path="reward_contract_tests.rs"]mod native_tests;
